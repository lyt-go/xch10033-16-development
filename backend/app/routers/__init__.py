"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, review_package

# 复审材料包的专用路由必须排在通用资源路由之前：
# /api/review-packages/... 与 /api/{module}/{entry_id} 等动态路径先由专用路由匹配。
ROUTERS = [
    review_package.router,
    review_package.link_router,
    resource.router,
]
