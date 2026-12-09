from fastapi import APIRouter,Depends,Request,Response

product_api = APIRouter(
    prefix="/api/product",
    tags=["product"]
)