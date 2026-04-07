import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "apps.main.app:app",
        host="10.0.0.2",
        port=8000,
        reload=True,
        lifespan="on",
        proxy_headers=True,
        forwarded_allow_ips="*"
    )
