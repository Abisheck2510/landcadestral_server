
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Form
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from fastapi import Request
from typing import List, Optional
import tempfile
import asyncio
import uuid
import shutil
import os
from apps.main.utils.centerlines_processor import process_centerlines_logic

from apps.main.routers.auth.auth import verify_token



protected_router = APIRouter(
    dependencies=[
        Depends(verify_token)
    ]
)

templates = Jinja2Templates(directory="apps/main/front_end/template")

# Global dict to hold progress state
progress_dict = {}

@protected_router.get("/centerline/progress/{task_id}")
async def stream_progress(task_id: str):
    async def event_generator():
        while True:
            # Check progress
            progress = progress_dict.get(task_id, 0)
            yield f"data: {progress}\n\n"
            if progress >= 100 or progress < 0: # 100 is done, negative meant error
                # Cleanup after a bit over
                if task_id in progress_dict:
                     progress_dict.pop(task_id, None)
                break
            await asyncio.sleep(0.5)
    
    return StreamingResponse(event_generator(), media_type="text/event-stream")

@protected_router.get("/centerline", response_class=HTMLResponse)
async def centerlines_page(request: Request, user : str = Depends(verify_token)):
    return templates.TemplateResponse("centerline.html", {"request": request, "username": user})

@protected_router.post("/centerline/generate")
async def generate_centerlines(
    survey_file: List[UploadFile] = File(...),
    subdiv_file: Optional[List[UploadFile]] = File(None),
    csv_file: UploadFile = File(...),
    offset: float = Form(...),
    task_id: str = Form(None),
    user: str = Depends(verify_token)
):
    temp_dir = tempfile.mkdtemp()
    
    def update_progress(p):
        if task_id:
            progress_dict[task_id] = p

    try:
        update_progress(1)
        # Save uploaded files
        survey_paths = []
        for sf in survey_file:
            path = os.path.join(temp_dir, sf.filename)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as buffer:
                shutil.copyfileobj(sf.file, buffer)
            survey_paths.append(path)
        
        subdiv_paths = []
        if subdiv_file:
            for sdf in subdiv_file:
                if sdf.filename:  # skip if missing
                    path = os.path.join(temp_dir, sdf.filename)
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "wb") as buffer:
                        shutil.copyfileobj(sdf.file, buffer)
                    subdiv_paths.append(path)
            
        csv_path = os.path.join(temp_dir, csv_file.filename)
        os.makedirs(os.path.dirname(csv_path), exist_ok=True)
        with open(csv_path, "wb") as buffer:
            shutil.copyfileobj(csv_file.file, buffer)

        update_progress(3)
        # Process
        zip_path = process_centerlines_logic(
            survey_paths, 
            subdiv_paths, 
            csv_path, 
            temp_dir, 
            offset,
            progress_callback=update_progress
        )
        zip_filename = os.path.basename(zip_path)

        update_progress(100)
        # streaming response
        def iterfile():
            with open(zip_path, mode="rb") as file_like:
                yield from file_like

        return StreamingResponse(
            iterfile(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename={zip_filename}"
            }
        )

    except Exception as e:
        shutil.rmtree(temp_dir)
        update_progress(-1) # Set error state
        raise HTTPException(status_code=400, detail=str(e))
