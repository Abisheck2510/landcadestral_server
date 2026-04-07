from fastapi.templating import Jinja2Templates
from fastapi import APIRouter, Request, HTTPException, Depends
from apps.main.models.model import Superadmin
from apps.main.database.db import get_db ,initialize_database
from datetime import datetime, timedelta
from apps.main.routers.auth.auth import verify_token

protected_router = APIRouter(
    dependencies=[Depends(verify_token)]
)
templates = Jinja2Templates(directory="apps/main/front_end/template")

@protected_router.on_event("startup")
async def startup_event():
    await initialize_database()
    db = next(get_db())

    if not db.query(Superadmin).filter(Superadmin.email == "user@gmail.com").first():
        superadmin = Superadmin(
            name="User",
            email="user@gmail.com", 
            password="user@123", 
        )
        db.add(superadmin)
        db.commit()
        db.refresh(superadmin)
        print("User row created successfully")
    else:
        print("User row already exists")


