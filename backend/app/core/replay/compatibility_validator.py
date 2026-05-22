from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from backend.app.core.portfolio.sector_observer_manager import (
    GATING_TAXONOMY_VERSION,
    NORMALIZATION_VERSION,
    GatingReason,
    coerce_gating_reason,
    gating_reason_category,
)


class CompatibilitySeverity(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    FATAL = "FATAL"

    @property
    def blocks_analysis(self) -> bool:
        return self in {CompatibilitySeverity.ERROR, CompatibilitySeverity.FATAL}


class CompatibilityCode(str, Enum):
    NORMALIZATION_VERSION_MISMATCH = "COMPAT_NORMALIZATION_VERSION_MISMATCH"
    GATING_TAXONOMY_VERSION_MISMATCH = "COMPAT_GATING_TAXONOMY_VERSION_MISMATCH"
    UNCLASSIFIED_GATING_REASON = "COMPAT_UNCLASSIFIED_GATING_REASON"
    UNKNOWN_GATING_REASON = "COMPAT_UNKNOWN_GATING_REASON"
    DEPRECATED_GATING_REASON = "COMPAT_DEPRECATED_GATING_REASON"
    GATING_CATEGORY_MISMATCH = "COMPAT_GATING_CATEGORY_MISMATCH"


@dataclass(frozen=True)
class ReplayCompatibilityIssue:
    code: CompatibilityCode
    severity: CompatibilitySeverity
    message: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize with explicit schema keys."""
        return {
            "code": self.code.value,
            "severity": self.severity.value,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplayCompatibilityIssue":
        """Deserialize with explicit schema keys."""
        return cls(
            code=CompatibilityCode(data["code"]),
            severity=CompatibilitySeverity(data["severity"]),
            message=data["message"],
        )


@dataclass(frozen=True)
class ReplayTrustProfile:
    trust_score_pct: float
    weighted_trust_score_pct: float
    trust_weighting_version: str
    semantic_integrity_state: str  # VERIFIED, DEGRADED, UNSAFE
    info_count: int
    warning_count: int
    error_count: int
    fatal_count: int
    analysis_allowed: bool
    deprecated_semantics_present: bool
    unknown_semantics_present: bool

    def to_dict(self) -> dict[str, Any]:
        """Serialize with explicit schema keys."""
        return {
            "trust_score_pct": self.trust_score_pct,
            "weighted_trust_score_pct": self.weighted_trust_score_pct,
            "trust_weighting_version": self.trust_weighting_version,
            "semantic_integrity_state": self.semantic_integrity_state,
            "info_count": self.info_count,
            "warning_count": self.warning_count,
            "error_count": self.error_count,
            "fatal_count": self.fatal_count,
            "analysis_allowed": self.analysis_allowed,
            "deprecated_semantics_present": self.deprecated_semantics_present,
            "unknown_semantics_present": self.unknown_semantics_present,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplayTrustProfile":
        """Deserialize with explicit schema keys."""
        return cls(
            trust_score_pct=data["trust_score_pct"],
            weighted_trust_score_pct=data["weighted_trust_score_pct"],
            trust_weighting_version=data["trust_weighting_version"],
            semantic_integrity_state=data["semantic_integrity_state"],
            info_count=data["info_count"],
            warning_count=data["warning_count"],
            error_count=data["error_count"],
            fatal_count=data["fatal_count"],
            analysis_allowed=data["analysis_allowed"],
            deprecated_semantics_present=data["deprecated_semantics_present"],
            unknown_semantics_present=data["unknown_semantics_present"],
        )


@dataclass(frozen=True)
class ReplayCompatibilityResult:
    compatible: bool
    issues: list[ReplayCompatibilityIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ReplayCompatibilityIssue]:
        return [issue for issue in self.issues if issue.severity == CompatibilitySeverity.ERROR]

    @property
    def warnings(self) -> list[ReplayCompatibilityIssue]:
        return [issue for issue in self.issues if issue.severity == CompatibilitySeverity.WARNING]

    @property
    def fatal(self) -> list[ReplayCompatibilityIssue]:
        return [issue for issue in self.issues if issue.severity == CompatibilitySeverity.FATAL]

    @property
    def trust_profile(self) -> ReplayTrustProfile:
        info_count = len([issue for issue in self.issues if issue.severity == CompatibilitySeverity.INFO])
        warning_count = len(self.warnings)
        error_count = len(self.errors)
        fatal_count = len(self.fatal)

        # 1. Flat score calculation
        penalty = (warning_count * 3.0) + (error_count * 25.0) + (fatal_count * 100.0)
        trust_score_pct = max(0.0, 100.0 - penalty)

        # 2. Weighted score calculation (Governance-weighted integrity)
        weighted_penalty = 0.0
        for issue in self.issues:
            if issue.code == CompatibilityCode.DEPRECATED_GATING_REASON:
                weighted_penalty += 1.0
            elif issue.code in {CompatibilityCode.UNKNOWN_GATING_REASON, CompatibilityCode.UNCLASSIFIED_GATING_REASON}:
                weighted_penalty += 5.0
            elif issue.code in {CompatibilityCode.GATING_TAXONOMY_VERSION_MISMATCH, CompatibilityCode.NORMALIZATION_VERSION_MISMATCH}:
                weighted_penalty += 30.0
            elif issue.code == CompatibilityCode.GATING_CATEGORY_MISMATCH:
                weighted_penalty += 40.0
        weighted_trust_score_pct = max(0.0, 100.0 - weighted_penalty)

        # 3. Semantic Integrity State derivation
        if not self.compatible:
            semantic_integrity_state = "UNSAFE"
        elif warning_count > 0:
            semantic_integrity_state = "DEGRADED"
        else:
            semantic_integrity_state = "VERIFIED"

        return ReplayTrustProfile(
            trust_score_pct=trust_score_pct,
            weighted_trust_score_pct=weighted_trust_score_pct,
            trust_weighting_version="trust_weighting_v1",
            semantic_integrity_state=semantic_integrity_state,
            info_count=info_count,
            warning_count=warning_count,
            error_count=error_count,
            fatal_count=fatal_count,
            analysis_allowed=self.compatible,
            deprecated_semantics_present=any(
                issue.code == CompatibilityCode.DEPRECATED_GATING_REASON
                for issue in self.issues
            ),
            unknown_semantics_present=any(
                issue.code == CompatibilityCode.UNKNOWN_GATING_REASON
                for issue in self.issues
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize with explicit schema keys."""
        return {
            "compatible": self.compatible,
            "issues": [issue.to_dict() for issue in self.issues],
            "trust_profile": self.trust_profile.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReplayCompatibilityResult":
        """Deserialize with explicit schema keys."""
        return cls(
            compatible=data["compatible"],
            issues=[ReplayCompatibilityIssue.from_dict(issue) for issue in data["issues"]],
        )


class ReplayCompatibilityValidator:
    """
    Validates replay semantic lineage before analysis consumes normalized signals.
    """

    def __init__(
        self,
        *,
        normalization_version: str = NORMALIZATION_VERSION,
        gating_taxonomy_version: str = GATING_TAXONOMY_VERSION,
        deprecated_reasons: set[str] | None = None,
    ):
        self.normalization_version = normalization_version
        self.gating_taxonomy_version = gating_taxonomy_version
        self.deprecated_reasons = deprecated_reasons or set()

    def validate_signal(self, signal: Any) -> ReplayCompatibilityResult:
        issues: list[ReplayCompatibilityIssue] = []
        normalization_version = self._read(signal, "normalization_version")
        gating_taxonomy_version = self._read(signal, "gating_taxonomy_version")
        gating_reason = self._read(signal, "gating_reason")

        if normalization_version != self.normalization_version:
            issues.append(
                ReplayCompatibilityIssue(
                    code=CompatibilityCode.NORMALIZATION_VERSION_MISMATCH,
                    severity=CompatibilitySeverity.ERROR,
                    message=(
                        f"Expected normalization_version={self.normalization_version}, "
                        f"got {normalization_version}"
                    ),
                )
            )

        if gating_taxonomy_version != self.gating_taxonomy_version:
            issues.append(
                ReplayCompatibilityIssue(
                    code=CompatibilityCode.GATING_TAXONOMY_VERSION_MISMATCH,
                    severity=CompatibilitySeverity.ERROR,
                    message=(
                        f"Expected gating_taxonomy_version={self.gating_taxonomy_version}, "
                        f"got {gating_taxonomy_version}"
                    ),
                )
            )

        coerced_reason = coerce_gating_reason(gating_reason)
        if coerced_reason is GatingReason.UNCLASSIFIED:
            issues.append(
                ReplayCompatibilityIssue(
                    code=CompatibilityCode.UNCLASSIFIED_GATING_REASON,
                    severity=CompatibilitySeverity.ERROR,
                    message=f"Unmapped gating_reason={gating_reason}",
                )
            )
        elif coerced_reason is GatingReason.UNKNOWN:
            issues.append(
                ReplayCompatibilityIssue(
                    code=CompatibilityCode.UNKNOWN_GATING_REASON,
                    severity=CompatibilitySeverity.WARNING,
                    message="Signal uses UNKNOWN gating reason",
                )
            )

        if gating_reason in self.deprecated_reasons:
            issues.append(
                ReplayCompatibilityIssue(
                    code=CompatibilityCode.DEPRECATED_GATING_REASON,
                    severity=CompatibilitySeverity.WARNING,
                    message=f"Deprecated gating_reason={gating_reason}",
                )
            )

        category = self._read(signal, "gating_reason_category")
        if category is not None:
            expected_category = gating_reason_category(coerced_reason)
            if category != expected_category:
                issues.append(
                    ReplayCompatibilityIssue(
                        code=CompatibilityCode.GATING_CATEGORY_MISMATCH,
                        severity=CompatibilitySeverity.ERROR,
                        message=f"Expected gating category={expected_category}, got {category}",
                    )
                )

        return ReplayCompatibilityResult(
            compatible=not any(issue.severity.blocks_analysis for issue in issues),
            issues=issues,
        )

    def _read(self, signal: Any, field_name: str) -> Any:
        if isinstance(signal, dict):
            return signal.get(field_name)
        return getattr(signal, field_name, None)
