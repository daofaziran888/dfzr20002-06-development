"""业务路由汇总：跨模块会展引擎 + 到场安排导入 + 通用资源路由。"""
from __future__ import annotations

from app.routers.resource import router as resource_router
from app.routers.exhibition_routes import exhibition_router
from app.routers.arrival_routes import arrival_router

# 固定路径必须先于 /api/{module}/{entry_id} 注册。
ROUTERS = [exhibition_router, arrival_router, resource_router]
