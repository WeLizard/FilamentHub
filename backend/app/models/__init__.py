"""SQLAlchemy models."""

from app.models.account_email_change_confirmation import AccountEmailChangeConfirmation
from app.models.admin_action_confirmation import AdminActionConfirmation
from app.models.agent_connect_request import AgentConnectRequest
from app.models.agent_proposal import AgentProposal
from app.models.app_setting import AppSetting
from app.models.audit_event import AuditEvent
from app.models.bad_word import BadWord
from app.models.brand import Brand
from app.models.brand_country_cell import BrandCountryCell
from app.models.brand_invite import BrandInvite
from app.models.brand_monthly_analytics_release import BrandMonthlyAnalyticsRelease
from app.models.brand_request import BrandRequest, BrandRequestStatus, BrandRequestType
from app.models.brand_slug_redirect import BrandSlugRedirect
from app.models.brand_territorial_grant import (
    BrandTerritorialGrant,
    GrantSource,
    GrantStatus,
)
from app.models.bundle import (
    Bundle,
    BundleImport,
    BundleImportStatus,
    BundleSource,
    BundleStatus,
)
from app.models.calculator_gcode_artifact import CalculatorGcodeArtifact
from app.models.calculator_history_entry import CalculatorHistoryEntry
from app.models.calculator_profile import UserCalculatorProfile
from app.models.catalog_curation import CatalogCurationProposal
from app.models.catalog_curation_service_account import CatalogCurationServiceAccount
from app.models.catalog_import import CatalogImportBatch
from app.models.catalog_quote_check import (
    CatalogImageConfirmation,
    CatalogQuoteCheck,
    CatalogQuoteCheckJob,
)
from app.models.crm import (
    CrmCustomer,
    CrmCustomerSearchToken,
    CrmOrder,
    CrmOrderSpoolReservation,
    CrmOrderStatus,
    CrmQuote,
    CrmQuoteEvent,
    CrmQuoteEventType,
    CrmQuoteLine,
    CrmQuoteStatus,
    CrmQuoteVersion,
    CrmReservationStatus,
)
from app.models.currency import Currency
from app.models.edge_node import EdgeNode, EdgeNodeCredential, EdgeNodePairing
from app.models.email_communication import EmailMessage, EmailSendReservation, EmailThread
from app.models.feedback import Feedback, FeedbackMessage, FeedbackStatus, FeedbackType
from app.models.filament import Filament
from app.models.filament_analytics_event import FilamentAnalyticsEvent
from app.models.filament_correction_request import FilamentCorrectionRequest
from app.models.filament_country_cell import CountryAvailability, FilamentCountryCell
from app.models.filament_duplicate_review import FilamentDuplicateReview
from app.models.filament_line import FilamentLine
from app.models.filament_qr_alias import FilamentQrAlias
from app.models.filament_review import FilamentReview
from app.models.filament_slug_redirect import FilamentSlugRedirect
from app.models.material_mapping import MaterialMapping, MaterialMappingPriority
from app.models.material_property import MaterialProperty
from app.models.material_slot_assignment import MaterialSlotAssignment
from app.models.material_system import MaterialSlot, MaterialSystem, PhysicalPrinterConnector
from app.models.notification import DeletedPresetDecisionItem, Notification, NotificationType
from app.models.notification_campaign import NotificationCampaign, NotificationCampaignRecipient
from app.models.octoprint_bridge import OctoPrintBridgeConnection, OctoPrintBridgeEvent
from app.models.orca_printer_connection_observation import OrcaPrinterConnectionObservation
from app.models.orca_profile_sync import OrcaProfileBinding, OrcaProfileSyncScope
from app.models.orca_schema_observation import OrcaSchemaObservation
from app.models.orca_slice_report import OrcaSliceReport
from app.models.organization import (
    Organization,
    OrganizationBrandAccess,
    OrganizationMemberRole,
    OrganizationMembership,
)
from app.models.organization_label_preset import OrganizationLabelPreset
from app.models.password_reset_token import PasswordResetToken
from app.models.physical_printer_profile import UserPrinterProfileLink
from app.models.preset import Preset, PresetModerationStatus
from app.models.preset_funnel_event import PresetFunnelEvent
from app.models.preset_gate_state import PresetGateState, PresetGateStateSource
from app.models.preset_printer import PresetPrinter
from app.models.preset_usage_event import PresetUsageEvent, PresetUsageEventType
from app.models.preset_version import PresetVersion, PresetVersionSource
from app.models.print_job import PrintJob, PrintJobEvent, PrintJobMaterial, PrintJobStatus
from app.models.print_problem import PrintProblem, PrintProblemSeverity
from app.models.print_profile import PrintProfile
from app.models.print_profile_configuration import PrintProfileConfigurationLink
from app.models.print_profile_filament import PrintProfileFilament
from app.models.print_profile_printer import PrintProfilePrinter
from app.models.printer import Printer
from app.models.printer_bridge_credential import PrinterBridgeCredential
from app.models.printer_bridge_observation import (
    MaterialSlotObservation,
    PhysicalPrinterStatusObservation,
)
from app.models.printer_bridge_receipt import PrinterBridgeReceipt
from app.models.printer_connection_binding import PrinterConnectionBinding
from app.models.printer_connection_recovery import PrinterConnectionRecovery
from app.models.printer_distinct_pair import PrinterDistinctPair
from app.models.printer_identity import PrinterIdentity, WorkshopPrinterIdentity
from app.models.printer_profile import PrinterProfile
from app.models.printer_request import PrinterRequest, PrinterRequestStatus
from app.models.printer_usage_waiting import PrinterUsageWaiting
from app.models.qr_identity import (
    QrManufacturerBatch,
    QrManufacturerBatchItem,
    QrManufacturerBatchMode,
    QrManufacturerBatchStatus,
    QrManufacturerInstanceState,
    QrManufacturerInstanceStatus,
    QrOperationReceipt,
    QrUserBindingState,
    QrUserSpoolBinding,
)
from app.models.refresh_session import RefreshSession
from app.models.revoked_token import RevokedToken
from app.models.service_account_access_log import ServiceAccountAccessLog
from app.models.shared_quote import SharedQuote
from app.models.spool_batch_receipt import SpoolBatchReceipt
from app.models.spool_collection import SpoolCollection, SpoolCollectionMember
from app.models.spool_compat_resource import (
    SpoolCompatFieldDefinition,
    SpoolCompatResource,
    SpoolCompatResourceExtra,
    SpoolCompatWireCounter,
)
from app.models.spool_tag import SpoolTag
from app.models.stock_alert_rule import StockAlertRule
from app.models.subscription import Subscription, SubscriptionStatus
from app.models.sync_device import SyncDevice
from app.models.sync_history import SyncHistory, SyncOperation, SyncPresetType, SyncStatus
from app.models.sync_preset_state import SyncPresetState
from app.models.sync_report import SyncReport, SyncReportChunk, SyncReportItem
from app.models.text_review_flag import TextReviewFlag, TextReviewFlagStatus
from app.models.user import User, UserRole
from app.models.user_achievement import UserAchievement
from app.models.user_label_preset import UserLabelPreset
from app.models.user_legal_acceptance import UserLegalAcceptance
from app.models.user_limit import UserLimit
from app.models.user_printer_device import UserPrinterDevice
from app.models.user_saved_preset import UserSavedPreset, UserSavedPresetTarget
from app.models.user_spool import UserSpool, UserSpoolState
from app.models.weighted_preset_refresh_job import WeightedPresetRefreshJob
from app.models.wiki_article import (
    WikiArticle,
    WikiArticleProvenance,
    WikiArticleStatus,
    WikiGuideProgress,
)
from app.models.wiki_category import WikiCategory
from app.models.wiki_feedback import WikiArticleFeedback, WikiFeedbackType
from app.models.wiki_media import WikiMediaAsset
from app.models.wiki_revision import (
    WikiReviewVerdict,
    WikiRevision,
    WikiRevisionAuthorship,
    WikiRevisionReview,
    WikiRevisionStatus,
)
from app.models.wiki_space import WikiSpace
from app.models.word_substitute import WordSubstitute
from app.models.workshop import Workshop, WorkshopEvent, WorkshopInvite, WorkshopMember
from app.models.workstation_key import WorkstationKey

__all__ = [
    "Workshop",
    "WorkshopEvent",
    "WorkshopInvite",
    "WorkshopMember",
    "AccountEmailChangeConfirmation",
    "AdminActionConfirmation",
    "AuditEvent",
    "BadWord",
    "TextReviewFlag",
    "TextReviewFlagStatus",
    "WordSubstitute",
    "Currency",
    "Brand",
    "BrandCountryCell",
    "BrandTerritorialGrant",
    "GrantSource",
    "GrantStatus",
    "BrandInvite",
    "BrandMonthlyAnalyticsRelease",
    "BrandRequest",
    "BrandRequestStatus",
    "BrandRequestType",
    "BrandSlugRedirect",
    "Bundle",
    "BundleImport",
    "BundleImportStatus",
    "BundleSource",
    "BundleStatus",
    "AppSetting",
    "CalculatorHistoryEntry",
    "CalculatorGcodeArtifact",
    "CatalogCurationProposal",
    "CatalogCurationServiceAccount",
    "AgentConnectRequest",
    "ServiceAccountAccessLog",
    "AgentProposal",
    "CatalogImportBatch",
    "CatalogImageConfirmation",
    "CatalogQuoteCheck",
    "CatalogQuoteCheckJob",
    "UserCalculatorProfile",
    "CrmCustomer",
    "CrmCustomerSearchToken",
    "CrmOrder",
    "CrmOrderSpoolReservation",
    "CrmOrderStatus",
    "CrmQuote",
    "CrmQuoteEvent",
    "CrmQuoteEventType",
    "CrmQuoteLine",
    "CrmQuoteStatus",
    "CrmQuoteVersion",
    "CrmReservationStatus",
    "Feedback",
    "FeedbackMessage",
    "FeedbackType",
    "FeedbackStatus",
    "EmailMessage",
    "EmailSendReservation",
    "EmailThread",
    "Filament",
    "FilamentCountryCell",
    "FilamentCorrectionRequest",
    "FilamentDuplicateReview",
    "FilamentAnalyticsEvent",
    "CountryAvailability",
    "FilamentLine",
    "FilamentQrAlias",
    "FilamentReview",
    "FilamentSlugRedirect",
    "MaterialMapping",
    "MaterialMappingPriority",
    "MaterialProperty",
    "MaterialSlotAssignment",
    "MaterialSlot",
    "MaterialSystem",
    "PhysicalPrinterConnector",
    "MaterialSlotObservation",
    "PhysicalPrinterStatusObservation",
    "EdgeNode",
    "EdgeNodeCredential",
    "EdgeNodePairing",
    "PrinterBridgeCredential",
    "PrinterConnectionRecovery",
    "PrinterDistinctPair",
    "PrinterBridgeReceipt",
    "PrinterUsageWaiting",
    "Notification",
    "DeletedPresetDecisionItem",
    "NotificationCampaign",
    "NotificationCampaignRecipient",
    "NotificationType",
    "OctoPrintBridgeConnection",
    "OctoPrintBridgeEvent",
    "OrcaPrinterConnectionObservation",
    "OrcaProfileBinding",
    "OrcaProfileSyncScope",
    "OrcaSchemaObservation",
    "OrcaSliceReport",
    "Organization",
    "OrganizationBrandAccess",
    "OrganizationMembership",
    "OrganizationMemberRole",
    "OrganizationLabelPreset",
    "Preset",
    "PresetFunnelEvent",
    "PresetGateState",
    "PresetGateStateSource",
    "PresetUsageEvent",
    "PresetUsageEventType",
    "PresetVersion",
    "PresetVersionSource",
    "PasswordResetToken",
    "RefreshSession",
    "SpoolCollection",
    "StockAlertRule",
    "SpoolCollectionMember",
    "WorkstationKey",
    "RevokedToken",
    "PresetModerationStatus",
    "PresetPrinter",
    "Printer",
    "PrinterConnectionBinding",
    "PrinterIdentity",
    "WorkshopPrinterIdentity",
    "PrinterRequest",
    "PrinterRequestStatus",
    "QrManufacturerBatch",
    "QrManufacturerBatchItem",
    "QrManufacturerBatchMode",
    "QrManufacturerBatchStatus",
    "QrManufacturerInstanceState",
    "QrManufacturerInstanceStatus",
    "QrOperationReceipt",
    "QrUserBindingState",
    "QrUserSpoolBinding",
    "PrinterProfile",
    "PrintProblem",
    "PrintProblemSeverity",
    "PrintJob",
    "PrintJobEvent",
    "PrintJobMaterial",
    "PrintJobStatus",
    "UserPrinterProfileLink",
    "PrintProfile",
    "PrintProfileConfigurationLink",
    "PrintProfilePrinter",
    "PrintProfileFilament",
    "SharedQuote",
    "SpoolTag",
    "SpoolCompatFieldDefinition",
    "SpoolCompatResource",
    "SpoolCompatResourceExtra",
    "SpoolCompatWireCounter",
    "Subscription",
    "SubscriptionStatus",
    "SyncDevice",
    "SyncHistory",
    "SyncOperation",
    "SyncPresetType",
    "SyncPresetState",
    "SyncReport",
    "SyncReportChunk",
    "SyncReportItem",
    "SyncStatus",
    "User",
    "UserAchievement",
    "UserLegalAcceptance",
    "UserLabelPreset",
    "UserPrinterDevice",
    "UserRole",
    "UserSavedPreset",
    "UserSavedPresetTarget",
    "SpoolBatchReceipt",
    "UserLimit",
    "UserSpool",
    "UserSpoolState",
    "WeightedPresetRefreshJob",
    "WikiArticle",
    "WikiArticleProvenance",
    "WikiArticleFeedback",
    "WikiArticleStatus",
    "WikiGuideProgress",
    "WikiCategory",
    "WikiFeedbackType",
    "WikiMediaAsset",
    "WikiRevision",
    "WikiRevisionAuthorship",
    "WikiRevisionReview",
    "WikiRevisionStatus",
    "WikiReviewVerdict",
    "WikiSpace",
]
