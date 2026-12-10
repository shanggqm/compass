"""Bind deployment-approved rates and token limits to a concrete provider revision."""

from sqlalchemy import or_, select

from compass_agent.models.entities import Provider
from compass_agent.settings import AutonomyModelProfile


def budget_profile(profiles, provider):
    rates = (provider.generation_profile or {}).get("analysis_budget")
    if rates is not None:
        return AutonomyModelProfile(
            provider_id=provider.id,
            sdk_model=provider.sdk_model,
            api_base=provider.base_url,
            binding_version=provider.binding_version,
            **rates,
        )
    matches = [
        profile
        for profile in profiles
        if profile.provider_id == provider.id
        and profile.api_base == provider.base_url
        and profile.sdk_model == provider.sdk_model
        and (profile.api_model is None or profile.api_model == provider.api_model)
        and (
            profile.sdk_model is not None
            or profile.api_model is not None
            or profile.binding_version == provider.binding_version
        )
    ]
    if len(matches) == 1:
        return matches[0].model_copy(update={"binding_version": provider.binding_version})
    return None


def bound_profiles(tx, profiles):
    providers = tx.scalars(
        select(Provider)
        .where(
            or_(
                Provider.generation_profile.is_not(None),
                Provider.id.in_({p.provider_id for p in profiles}),
            )
        )
        .order_by(Provider.id)
    )
    return [
        profile.model_dump(mode="json")
        for provider in providers
        if (profile := budget_profile(profiles, provider)) is not None
    ]
