"""API route definitions.

Route handlers delegate to AgentConfigService for all operations,
ensuring validation happens in the shared service layer before
any lookup or mutation.
"""

from fastapi import APIRouter, HTTPException
from typing import List, Dict, Optional

from src.agent import AgentStatus
from src.api.services import AgentConfigService, BatchUpdateError
from src.common.errors import AgentOrchestratorError

router = APIRouter()
service = AgentConfigService()


@router.get("/agents")
async def list_agents(status: Optional[str] = None, group: Optional[str] = None):
    status_filter = AgentStatus(status) if status else None
    agents = service.list_agents(status=status_filter, group=group)
    return {"agents": agents}


@router.post("/agents")
async def register_agent(name: str, agent_type: str, config: Optional[Dict] = None):
    try:
        agent_id = service.register_agent(name, agent_type, config)
    except BatchUpdateError as e:
        raise HTTPException(status_code=400, detail=e.errors)
    return {"agent_id": agent_id, "status": "registered"}


@router.get("/agents/{agent_id}")
async def get_agent(agent_id: str):
    agent = service.get_agent(agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.delete("/agents/{agent_id}")
async def delete_agent(agent_id: str):
    try:
        service.delete_agent(agent_id)
    except BatchUpdateError as e:
        raise HTTPException(status_code=404, detail=e.errors)
    return {"status": "deleted"}


@router.post("/agents/{agent_id}/start")
async def start_agent(agent_id: str):
    try:
        service.update_agent_status(agent_id, AgentStatus.RUNNING)
    except BatchUpdateError as e:
        raise HTTPException(status_code=409, detail=e.errors)
    return {"status": "started"}


@router.post("/agents/{agent_id}/stop")
async def stop_agent(agent_id: str):
    try:
        service.update_agent_status(agent_id, AgentStatus.PAUSED)
    except BatchUpdateError as e:
        raise HTTPException(status_code=409, detail=e.errors)
    return {"status": "stopped"}


@router.get("/agents/count")
async def agent_count():
    return {"count": service.count_agents()}


@router.post("/agents/batch/status")
async def batch_update_status(updates: List[Dict[str, str]]):
    """Batch update agent statuses — all-or-nothing.

    Validation runs on every entry before any mutation occurs.
    """
    try:
        results = service.batch_update_status(updates)
    except BatchUpdateError as e:
        raise HTTPException(status_code=400, detail=e.errors)
    return {"results": results, "count": len(results)}
