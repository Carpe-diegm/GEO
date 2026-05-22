from backend.app.core.portfolio.sector_observer_manager import (
    GATING_TAXONOMY_VERSION,
    NORMALIZATION_VERSION,
    GatingReason,
    SectorExpansionSignal,
)
from backend.app.core.replay.compatibility_validator import (
    CompatibilityCode,
    CompatibilitySeverity,
    ReplayCompatibilityValidator,
    ReplayCompatibilityIssue,
    ReplayCompatibilityResult,
    ReplayTrustProfile,
)


def test_replay_compatibility_accepts_current_signal_lineage():
    signal = SectorExpansionSignal(
        sector="TELECOM",
        eligible=True,
        alpha_bps=4.0,
        gating_reason=GatingReason.ELIGIBLE.value,
    )

    result = ReplayCompatibilityValidator().validate_signal(signal)

    assert result.compatible is True
    assert result.issues == []
    assert result.trust_profile.trust_score_pct == 100.0
    assert result.trust_profile.analysis_allowed is True


def test_replay_compatibility_rejects_version_mismatch():
    signal = {
        "sector": "IT",
        "eligible": False,
        "alpha_bps": 0.0,
        "normalization_version": "sector_signal_legacy",
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": GatingReason.OBSERVER_NOT_ELIGIBLE.value,
    }

    result = ReplayCompatibilityValidator().validate_signal(signal)

    assert result.compatible is False
    assert result.errors[0].code is CompatibilityCode.NORMALIZATION_VERSION_MISMATCH
    assert result.errors[0].severity is CompatibilitySeverity.ERROR
    assert result.trust_profile.analysis_allowed is False


def test_replay_compatibility_rejects_taxonomy_mismatch():
    signal = {
        "sector": "IT",
        "eligible": False,
        "alpha_bps": 0.0,
        "normalization_version": NORMALIZATION_VERSION,
        "gating_taxonomy_version": "gating_taxonomy_legacy",
        "gating_reason": GatingReason.OBSERVER_NOT_ELIGIBLE.value,
    }

    result = ReplayCompatibilityValidator().validate_signal(signal)

    assert result.compatible is False
    assert result.errors[0].code is CompatibilityCode.GATING_TAXONOMY_VERSION_MISMATCH
    assert result.errors[0].severity.blocks_analysis is True


def test_replay_compatibility_rejects_unclassified_reason():
    signal = {
        "normalization_version": NORMALIZATION_VERSION,
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": "free text reason",
    }

    result = ReplayCompatibilityValidator().validate_signal(signal)

    assert result.compatible is False
    assert result.errors[0].code is CompatibilityCode.UNCLASSIFIED_GATING_REASON


def test_replay_compatibility_warns_on_deprecated_reason():
    signal = {
        "normalization_version": NORMALIZATION_VERSION,
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": GatingReason.UNKNOWN.value,
    }

    validator = ReplayCompatibilityValidator(
        deprecated_reasons={GatingReason.UNKNOWN.value}
    )
    result = validator.validate_signal(signal)

    assert result.compatible is True
    assert [issue.code for issue in result.warnings] == [
        CompatibilityCode.UNKNOWN_GATING_REASON,
        CompatibilityCode.DEPRECATED_GATING_REASON,
    ]
    assert result.warnings[0].severity is CompatibilitySeverity.WARNING
    assert result.warnings[0].severity.blocks_analysis is False
    assert result.trust_profile.warning_count == 2
    assert result.trust_profile.deprecated_semantics_present is True
    assert result.trust_profile.unknown_semantics_present is True


def test_replay_compatibility_rejects_category_mismatch():
    signal = {
        "normalization_version": NORMALIZATION_VERSION,
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": GatingReason.REGIME_BLOCKED_STRESSED.value,
        "gating_reason_category": "SESSION_CLOSED",
    }

    result = ReplayCompatibilityValidator().validate_signal(signal)

    assert result.compatible is False
    assert result.errors[0].code is CompatibilityCode.GATING_CATEGORY_MISMATCH


def test_compatibility_severity_fatal_blocks_analysis():
    assert CompatibilitySeverity.FATAL.blocks_analysis is True
    assert CompatibilitySeverity.ERROR.blocks_analysis is True
    assert CompatibilitySeverity.WARNING.blocks_analysis is False
    assert CompatibilitySeverity.INFO.blocks_analysis is False


def test_replay_trust_profile_scores_warning_and_error_impact():
    warning_signal = {
        "normalization_version": NORMALIZATION_VERSION,
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": GatingReason.UNKNOWN.value,
    }
    error_signal = {
        "normalization_version": "legacy",
        "gating_taxonomy_version": GATING_TAXONOMY_VERSION,
        "gating_reason": GatingReason.UNKNOWN.value,
    }

    warning_profile = ReplayCompatibilityValidator().validate_signal(warning_signal).trust_profile
    error_profile = ReplayCompatibilityValidator().validate_signal(error_signal).trust_profile

    assert warning_profile.trust_score_pct == 97.0
    assert warning_profile.analysis_allowed is True
    assert error_profile.trust_score_pct == 72.0
    assert error_profile.analysis_allowed is False


def test_replay_compatibility_serialization():
    # Construct an issue
    issue = ReplayCompatibilityIssue(
        code=CompatibilityCode.DEPRECATED_GATING_REASON,
        severity=CompatibilitySeverity.WARNING,
        message="Gating reason is deprecated"
    )
    
    # Serialize issue
    issue_dict = issue.to_dict()
    assert issue_dict == {
        "code": "COMPAT_DEPRECATED_GATING_REASON",
        "severity": "WARNING",
        "message": "Gating reason is deprecated"
    }
    
    # Deserialize issue
    issue_deserialized = ReplayCompatibilityIssue.from_dict(issue_dict)
    assert issue_deserialized == issue

    # Construct compatibility result with issues
    result = ReplayCompatibilityResult(
        compatible=True,
        issues=[issue]
    )
    
    # Verify trust profile properties first
    profile = result.trust_profile
    assert profile.trust_score_pct == 97.0
    assert profile.weighted_trust_score_pct == 99.0
    assert profile.trust_weighting_version == "trust_weighting_v1"
    assert profile.semantic_integrity_state == "DEGRADED"
    
    # Serialize profile
    profile_dict = profile.to_dict()
    assert profile_dict == {
        "trust_score_pct": 97.0,
        "weighted_trust_score_pct": 99.0,
        "trust_weighting_version": "trust_weighting_v1",
        "semantic_integrity_state": "DEGRADED",
        "info_count": 0,
        "warning_count": 1,
        "error_count": 0,
        "fatal_count": 0,
        "analysis_allowed": True,
        "deprecated_semantics_present": True,
        "unknown_semantics_present": False,
    }

    # Deserialize profile
    profile_deserialized = ReplayTrustProfile.from_dict(profile_dict)
    assert profile_deserialized == profile

    # Serialize result
    result_dict = result.to_dict()
    assert result_dict["compatible"] is True
    assert result_dict["issues"] == [issue_dict]
    assert result_dict["trust_profile"] == profile_dict

    # Deserialize result
    result_deserialized = ReplayCompatibilityResult.from_dict(result_dict)
    assert result_deserialized.compatible == result.compatible
    assert len(result_deserialized.issues) == 1
    assert result_deserialized.issues[0] == issue


def test_weighted_trust_score_calculation():
    # 1. Deprecated Gating Reason (-1)
    r1 = ReplayCompatibilityResult(
        compatible=True,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.DEPRECATED_GATING_REASON,
                severity=CompatibilitySeverity.WARNING,
                message="deprecated"
            )
        ]
    )
    assert r1.trust_profile.weighted_trust_score_pct == 99.0
    
    # 2. Unknown or Unclassified Reason (-5)
    r2 = ReplayCompatibilityResult(
        compatible=True,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.UNKNOWN_GATING_REASON,
                severity=CompatibilitySeverity.WARNING,
                message="unknown"
            )
        ]
    )
    assert r2.trust_profile.weighted_trust_score_pct == 95.0

    # 3. Version Mismatches (-30)
    r3 = ReplayCompatibilityResult(
        compatible=False,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.GATING_TAXONOMY_VERSION_MISMATCH,
                severity=CompatibilitySeverity.ERROR,
                message="mismatch"
            )
        ]
    )
    assert r3.trust_profile.weighted_trust_score_pct == 70.0

    # 4. Category Mismatch (-40)
    r4 = ReplayCompatibilityResult(
        compatible=False,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.GATING_CATEGORY_MISMATCH,
                severity=CompatibilitySeverity.ERROR,
                message="mismatch"
            )
        ]
    )
    assert r4.trust_profile.weighted_trust_score_pct == 60.0

    # 5. Combined / Multiple Issues
    r5 = ReplayCompatibilityResult(
        compatible=False,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.GATING_CATEGORY_MISMATCH,
                severity=CompatibilitySeverity.ERROR,
                message="mismatch"
            ),
            ReplayCompatibilityIssue(
                code=CompatibilityCode.DEPRECATED_GATING_REASON,
                severity=CompatibilitySeverity.WARNING,
                message="deprecated"
            ),
            ReplayCompatibilityIssue(
                code=CompatibilityCode.UNKNOWN_GATING_REASON,
                severity=CompatibilitySeverity.WARNING,
                message="unknown"
            )
        ]
    )
    # Total deduction: 40 + 1 + 5 = 46. Remaining: 54.0
    assert r5.trust_profile.weighted_trust_score_pct == 54.0
    
    # Trust score pct (flat) should be 100 - (2 * 3.0 + 1 * 25.0) = 100 - 31 = 69.0
    assert r5.trust_profile.trust_score_pct == 69.0


def test_semantic_integrity_state_derivation():
    # 1. VERIFIED (compatible, no warnings)
    r1 = ReplayCompatibilityResult(compatible=True, issues=[])
    assert r1.trust_profile.semantic_integrity_state == "VERIFIED"

    # 2. DEGRADED (compatible, with warnings/info)
    r2 = ReplayCompatibilityResult(
        compatible=True,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.DEPRECATED_GATING_REASON,
                severity=CompatibilitySeverity.WARNING,
                message="warning"
            )
        ]
    )
    assert r2.trust_profile.semantic_integrity_state == "DEGRADED"

    # 3. UNSAFE (not compatible due to errors/fatals)
    r3 = ReplayCompatibilityResult(
        compatible=False,
        issues=[
            ReplayCompatibilityIssue(
                code=CompatibilityCode.NORMALIZATION_VERSION_MISMATCH,
                severity=CompatibilitySeverity.ERROR,
                message="error"
            )
        ]
    )
    assert r3.trust_profile.semantic_integrity_state == "UNSAFE"

