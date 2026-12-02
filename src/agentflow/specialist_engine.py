"""Versioned specialist profiles composed for the existing SubagentDispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .global_config import SUBAGENT_ROLES


@dataclass(frozen=True)
class SpecialistProfile:
    profile_id: str
    version: int
    dispatch_role: str
    competencies: tuple[str, ...]
    knowledge: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    required_capabilities: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    validation: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if (not self.profile_id or self.version < 1 or self.dispatch_role not in SUBAGENT_ROLES
                or not self.competencies):
            raise ValueError("invalid specialist profile")


@dataclass(frozen=True)
class Specialization:
    profiles: tuple[tuple[str, int], ...]
    dispatch_role: str
    competencies: tuple[str, ...]
    knowledge: tuple[str, ...]
    skills: tuple[str, ...]
    required_capabilities: tuple[str, ...]
    restrictions: tuple[str, ...]
    validation: tuple[str, ...]
    evidence_refs: tuple[str, ...]


class SpecialistEngine:
    def __init__(self, profiles: Iterable[SpecialistProfile]) -> None:
        entries = tuple(profiles)
        if len({profile.profile_id for profile in entries}) != len(entries):
            raise ValueError("duplicate specialist profile")
        self._profiles = {profile.profile_id: profile for profile in entries}

    def profile(self, profile_id: str) -> SpecialistProfile:
        return self._profiles[profile_id]

    def compose(self, profile_ids: Iterable[str]) -> Specialization:
        selected = [self.profile(profile_id) for profile_id in dict.fromkeys(profile_ids)]
        if not selected:
            raise ValueError("specialization_requires_profile")

        def merged(field: str) -> tuple[str, ...]:
            return tuple(dict.fromkeys(value for profile in selected for value in getattr(profile, field)))

        required = merged("required_capabilities")
        restrictions = merged("restrictions")
        if any(f"deny:{capability}" in restrictions for capability in required):
            raise ValueError("specialist_capability_conflict")
        return Specialization(tuple((profile.profile_id, profile.version) for profile in selected),
                              selected[0].dispatch_role, merged("competencies"), merged("knowledge"),
                              merged("skills"), required,
                              restrictions, merged("validation"), merged("evidence_refs"))


def initial_profiles() -> SpecialistEngine:
    """Provider-neutral starter profiles; no unverified tool is auto-granted."""
    definitions = (
        ("architecture", "code_analysis", "software architecture", "architecture_review", "system boundaries"),
        ("frontend", "development", "frontend development", "interface_tests", "adaptive design engineering"),
        ("backend", "development", "backend development", "backend_tests", "service contracts"),
        ("ui_ux", "development", "user interface and experience", "usability_review", "accessibility"),
        ("security", "code_analysis", "security analysis", "security_review", "threat boundaries"),
        ("testing", "testing", "software testing", "test_evidence", "test strategy"),
        ("documentation", "documentation", "technical documentation", "documentation_review", "source accuracy"),
        ("research", "research", "research and source evaluation", "source_verification", "source provenance"),
        ("marketing", "research", "marketing analysis", "claim_evidence", "claim substantiation"),
    )
    profiles = [SpecialistProfile(name, 1, role, (competence,),
                                  knowledge=(knowledge,),
                                  restrictions=("no_scope_expansion",),
                                  validation=(criterion,))
                for name, role, competence, criterion, knowledge in definitions]
    profiles = [SpecialistProfile(
        "frontend", 2, "development",
        ("frontend development", "design engineering", "interface analysis",
         "interface implementation", "frontend refactoring"),
        knowledge=(
            "adaptive design-system assessment: tokens, semantic colors, typography, spacing, grids, reusable components, themes, icon consistency, hierarchy",
            "product-specific visual identity and responsive layout for mobile, tablet, and desktop; Vercel, Linear, and Apple are quality references, not identities to copy",
            "accessible semantic HTML, keyboard and touch interaction, visible focus, contrast, screen-reader states, and reduced motion",
            "frontend performance: browser-native solutions first, then existing framework/dependencies; assess Core Web Vitals and bundle/image/font costs when scope and evidence justify it",
            "purposeful motion with natural easing, transform/opacity where appropriate, reduced-motion support, and measured behavior when relevant",
        ),
        skills=("frontend_analysis", "responsive_design", "accessibility_review",
                "interaction_design", "frontend_performance_review"),
        restrictions=("no_scope_expansion", "no_visual_identity_copying",
                      "no_unjustified_dependencies", "no_unverified_performance_claims",
                      "no_unnecessary_animation", "no_generalized_refactor_without_evidence"),
        validation=("identify frontend structure and existing patterns before coding",
                    "classify relevant capabilities APPLY, KEEP, SKIP, DEFER, or BLOCKED with concrete rationale",
                    "plan only justified changes and preserve existing functionality",
                    "validate relevant visual, responsive, accessibility, interaction, and performance behavior; report checks actually run and limitations",
                    "distinguish local/synthetic validation from real browser or provider validation"),
    ) if profile.profile_id == "frontend" else profile for profile in profiles]
    return SpecialistEngine(profiles)
