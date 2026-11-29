"""The campaign's code hooks (core/services/behaviours.py; apps/support/services/campaigns.py)."""
from apps.core.services.behaviours import HookContext, ModelBehaviour, register
from apps.core.services.door import Refused
from apps.support.services import campaigns


class CampaignBehaviour(ModelBehaviour):
    """A campaign's name is the value records store in source_name, so a name that records hold
    is not changed and that campaign is not deleted: either would leave those records naming
    nothing and drop them from its tally. Close it instead (status), and make a new one."""

    def before_save(self, ctx: HookContext) -> None:
        campaign = ctx.obj
        campaign.name = (campaign.name or '').strip()
        if not ctx.is_update and (campaign.config or {}).get('is_new') and not campaign.name:
            # `new` saves before anyone names it. The name is unique, so it is a stamp, and the
            # campaign stays off the source_name lists until it is named.
            campaign.name = f'{campaigns.UNNAMED}{campaigns._now_ms()}'
            campaign.status = 'closed'
        elif not campaign.name:
            raise Refused(400, 'campaign_name_required',
                          'A campaign needs a name: it is the value records store in source_name.')
        if not ctx.is_update and not campaign.status:
            campaign.status = campaigns.ACTIVE          # made to be named on records
        if ctx.is_update and 'name' in ctx.changed and 'status' not in ctx.changed:
            held = type(campaign).objects.filter(pk=campaign.pk).values_list('name', flat=True).first() or ''
            if held.startswith(campaigns.UNNAMED) and not campaign.name.startswith(campaigns.UNNAMED):
                campaign.status = campaigns.ACTIVE      # named for the first time: on the list
        if ctx.is_update and 'name' in ctx.changed:
            held = type(campaign).objects.filter(pk=campaign.pk).values_list('name', flat=True).first()
            where = campaigns.in_use(held)
            if where:
                raise Refused(409, 'campaign_name_in_use',
                              f"Records ({where} and maybe others) store '{held}' in source_name, so "
                              f"the name stays. Close this campaign and make a new one named "
                              f"'{campaign.name}'.", {'name': held, 'model_name': where})

    def after_save(self, ctx: HookContext) -> None:
        campaigns.clear()
        campaigns.recount(ctx.obj)

    def before_delete(self, ctx: HookContext) -> None:
        where = campaigns.in_use(ctx.obj.name)
        if where:
            raise Refused(409, 'campaign_in_use',
                          f"Records ({where} and maybe others) store '{ctx.obj.name}' in source_name. "
                          f"Close the campaign instead: it leaves the list and keeps its tally.",
                          {'name': ctx.obj.name, 'model_name': where})

    def after_delete(self, ctx: HookContext) -> None:
        campaigns.clear()


def register_support() -> None:
    register('campaign', CampaignBehaviour())
