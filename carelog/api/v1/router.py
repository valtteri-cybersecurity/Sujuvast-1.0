from fastapi import APIRouter

from carelog.api.v1.routers.alias_clients import router as alias_clients_router
from carelog.api.v1.routers.auth import router as auth_router
from carelog.api.v1.routers.clients import router as clients_router
from carelog.api.v1.routers.expenses import router as expenses_router
from carelog.api.v1.routers.invitations import router as invitations_router
from carelog.api.v1.routers.lifecycle import router as lifecycle_router
from carelog.api.v1.routers.notes import router as notes_router
from carelog.api.v1.routers.organization import router as organization_router
from carelog.api.v1.routers.planning import router as planning_router
from carelog.api.v1.routers.platform import router as platform_router
from carelog.api.v1.routers.report_engine import router as report_engine_router
from carelog.api.v1.routers.reports import router as reports_router
from carelog.api.v1.routers.services import router as services_router
from carelog.api.v1.routers.trips import router as trips_router
from carelog.api.v1.routers.users import router as users_router
from carelog.api.v1.routers.visits import router as visits_router

router = APIRouter(prefix="/api/v1")

router.include_router(auth_router)
router.include_router(lifecycle_router)
router.include_router(clients_router)
router.include_router(alias_clients_router)
router.include_router(services_router)
router.include_router(trips_router)
router.include_router(visits_router)
router.include_router(planning_router)
router.include_router(expenses_router)
router.include_router(reports_router)
router.include_router(report_engine_router)
router.include_router(notes_router)
router.include_router(users_router)
router.include_router(organization_router)
router.include_router(invitations_router)
router.include_router(platform_router)
