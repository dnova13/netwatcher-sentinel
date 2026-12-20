# Alembic 이 메타데이터를 인식하도록 모든 모델을 여기서 import 한다
from app.db.base import Base
from app.models.classification import ClassificationFinal, ClassificationRun, ReviewQueue
from app.models.content import Comment, CommentAuthorRaw, CommentVersion, Post
from app.models.gold import GoldEval, GoldItem
from app.models.legal import Case, EvidenceFile, LegalCandidate
from app.models.ops import AppSetting, AuditLog, BudgetCounter, SettingsHistory
from app.models.source import AnalysisRun, SiteProfile, Source, WatchTarget
from app.models.user import User

__all__ = [
    "AnalysisRun",
    "AppSetting",
    "AuditLog",
    "Base",
    "BudgetCounter",
    "Case",
    "ClassificationFinal",
    "ClassificationRun",
    "Comment",
    "CommentAuthorRaw",
    "CommentVersion",
    "EvidenceFile",
    "GoldEval",
    "GoldItem",
    "LegalCandidate",
    "Post",
    "ReviewQueue",
    "SettingsHistory",
    "SiteProfile",
    "Source",
    "User",
    "WatchTarget",
]
