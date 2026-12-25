"""ORM 模型汇总注册。"""
from app.models.auth import Permission, Role, User, role_permissions, user_roles
from app.models.assets import (
    Device,
    DeviceCredential,
    DeviceInterface,
    DeviceModel,
    DeviceSession,
    IconCategory,
    IconRegistry,
    PowerConnection,
    PowerUnit,
    Rack,
    RackInstallation,
    RackUnit,
    Room,
    Site,
)
from app.models.network import (
    AuditLog,
    CollectionResult,
    CollectionTask,
    DeviceConfigBackup,
    IpAddress,
    IpPrefix,
    Link,
    LinkEndpoint,
    LinkFault,
    Topology,
    TopologyEdge,
    TopologyNode,
    TopologyVersion,
    Vlan,
    Vrf,
)
from app.models.checkins import PeriodicTask, PeriodicTaskCheckin
from app.models.base import Base
from app.models.inventory import (
    InventoryUnit,
    Material,
    MaterialCategory,
    StockLoan,
    StockMovement,
    StockRequisition,
    Stocktake,
    StocktakeLine,
    StorageLocation,
    Warehouse,
)
from app.models.tasks import (
    ModulePublication,
    SlaPolicy,
    TaskDependency,
    TaskProgressEntry,
    WorkingCalendar,
    WorkTask,
)
from app.models.tickets import ItTicket, TicketWecomSync, WecomIntegrationSetting
from app.models.tools import NetworkToolResult, NetworkToolTask
from app.models.floorplans import FloorPlan
from app.models.printers import (
    Printer, PrinterAlert, PrinterAlertSetting, PrinterConsumable,
    PrinterConsumableChange, PrinterDriver, PrinterInspection, PrinterStatusEvent,
    PrinterTestPrint,
)

__all__ = [
    "Base", "User", "Role", "Permission", "user_roles", "role_permissions",
    "Site", "Room", "Rack", "RackUnit", "RackInstallation", "PowerUnit",
    "PowerConnection", "IconCategory", "IconRegistry", "DeviceModel", "Device",
    "DeviceInterface", "DeviceCredential", "DeviceSession",
    "Vrf", "Vlan", "IpPrefix", "IpAddress", "Link", "LinkEndpoint", "LinkFault",
    "Topology", "TopologyNode", "TopologyEdge", "TopologyVersion",
    "DeviceConfigBackup", "CollectionTask", "CollectionResult", "AuditLog",
    "WorkTask", "TaskProgressEntry", "ModulePublication", "SlaPolicy", "TaskDependency",
    "WorkingCalendar",     "ItTicket", "TicketWecomSync", "WecomIntegrationSetting",
    "PeriodicTask", "PeriodicTaskCheckin",
    "Warehouse", "StorageLocation", "MaterialCategory", "Material", "InventoryUnit",
    "StockMovement", "StockRequisition", "StockLoan", "Stocktake", "StocktakeLine",
    "NetworkToolTask", "NetworkToolResult",
    "FloorPlan",
    "Printer", "PrinterAlert", "PrinterAlertSetting", "PrinterConsumable",
    "PrinterConsumableChange", "PrinterDriver", "PrinterInspection",
    "PrinterStatusEvent", "PrinterTestPrint",
]
