"""v1 API 路由汇总。"""
from fastapi import APIRouter

from app.api.v1 import (
    ai, assets, auth, backups, checkins, collection, dashboard, data_backup, floorplans, inventory,
    ipam, links, printers, public, racks, remote, system, tasks, tickets, topology, wecom,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(ai.router)
api_router.include_router(auth.router)
api_router.include_router(backups.router)
api_router.include_router(collection.router)
api_router.include_router(dashboard.router)
api_router.include_router(data_backup.router)
api_router.include_router(assets.router)
api_router.include_router(ipam.router)
api_router.include_router(inventory.router)
api_router.include_router(links.router)
api_router.include_router(racks.router)
api_router.include_router(remote.router)
api_router.include_router(tasks.router)
api_router.include_router(checkins.router)
api_router.include_router(tickets.router)
api_router.include_router(topology.router)
api_router.include_router(floorplans.router)
api_router.include_router(printers.router)
api_router.include_router(public.router)
api_router.include_router(system.router)
api_router.include_router(wecom.router)

__all__ = ["api_router"]
