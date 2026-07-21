"""
Meta Ads MCP Server — your ad account
==============================================
Custom MCP server exposing the Meta (Facebook/Instagram) Marketing API
as tools, so Claude can act as your marketing manager: monitor
performance, audit budgets, create campaigns, and pull leads.

Transport: streamable HTTP at /mcp (for use as a Claude custom connector).

Environment variables:
  META_ACCESS_TOKEN   - system-user access token (never logged)
  META_AD_ACCOUNT_ID  - default ad account, e.g. act_<your_ad_account_id>
  PORT                - HTTP port (Railway sets this automatically)

Safety design:
  * All creation tools (campaign / ad set / ad) default to status=PAUSED
    so nothing spends money without human review.
  * The access token is only ever appended to outgoing Graph API calls;
    it is never returned in any tool output.
"""

import os
from typing import Any, Optional

import httpx
from mcp.server.fastmcp import FastMCP

GRAPH = "https://graph.facebook.com/v23.0"

mcp = FastMCP(
    "meta-ads",
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    stateless_http=True,
)


def _token() -> str:
    tok = os.environ.get("META_ACCESS_TOKEN", "")
    if not tok:
        raise RuntimeError("META_ACCESS_TOKEN env var is not set")
    return tok


def _account() -> str:
    acct = os.environ.get("META_AD_ACCOUNT_ID", "")
    if not acct:
        raise RuntimeError("META_AD_ACCOUNT_ID env var is not set")
    return acct if acct.startswith("act_") else f"act_{acct}"


async def graph(
    method: str,
    path: str,
    params: Optional[dict] = None,
    data: Optional[dict] = None,
) -> Any:
    """Call the Meta Graph API and return parsed JSON (or a clean error)."""
    params = dict(params or {})
    params["access_token"] = _token()
    url = f"{GRAPH}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=60) as client:
        if method == "GET":
            resp = await client.get(url, params=params)
        else:
            resp = await client.post(url, params=params, data=data or {})
    try:
        body = resp.json()
    except Exception:
        resp.raise_for_status()
        return {"raw": resp.text}
    if "error" in body:
        err = body["error"]
        # Never echo the token back in errors
        return {
            "error": True,
            "message": err.get("message", "Unknown Graph API error"),
            "type": err.get("type"),
            "code": err.get("code"),
            "error_subcode": err.get("error_subcode"),
            "fbtrace_id": err.get("fbtrace_id"),
        }
    return body


async def paged_get(path: str, params: dict, max_pages: int = 5) -> Any:
    """GET with cursor pagination, returning combined data list."""
    out: list = []
    result = await graph("GET", path, params)
    for _ in range(max_pages):
        if isinstance(result, dict) and result.get("error"):
            return result
        out.extend(result.get("data", []))
        after = result.get("paging", {}).get("cursors", {}).get("after")
        if not after or not result.get("paging", {}).get("next"):
            break
        p = dict(params)
        p["after"] = after
        result = await graph("GET", path, p)
    return {"data": out, "count": len(out)}


# ---------------------------------------------------------------------------
# Read / monitoring tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def get_account_info() -> Any:
    """Get the default ad account's details: name, status, currency, timezone,
    total amount spent, spend cap, and current balance."""
    return await graph("GET", _account(), {
        "fields": "id,name,account_status,currency,timezone_name,"
                  "amount_spent,spend_cap,balance,business_name,"
                  "min_daily_budget"
    })


@mcp.tool()
async def list_campaigns(
    status_filter: str = "ALL",
    limit: int = 100,
) -> Any:
    """List campaigns in the ad account with objective, status, budgets, and dates.

    status_filter: ALL, ACTIVE, PAUSED, or ARCHIVED.
    """
    params = {
        "fields": "id,name,objective,status,effective_status,"
                  "daily_budget,lifetime_budget,budget_remaining,"
                  "buying_type,special_ad_categories,start_time,stop_time,"
                  "created_time,updated_time",
        "limit": min(limit, 100),
    }
    if status_filter != "ALL":
        params["effective_status"] = f'["{status_filter}"]'
    return await paged_get(f"{_account()}/campaigns", params)


@mcp.tool()
async def list_adsets(
    campaign_id: str = "",
    status_filter: str = "ALL",
    limit: int = 100,
) -> Any:
    """List ad sets — for one campaign (pass campaign_id) or the whole account.
    Includes budgets, targeting summary, optimization goal, and schedule."""
    path = f"{campaign_id}/adsets" if campaign_id else f"{_account()}/adsets"
    params = {
        "fields": "id,name,campaign_id,status,effective_status,"
                  "daily_budget,lifetime_budget,budget_remaining,"
                  "optimization_goal,billing_event,bid_amount,bid_strategy,"
                  "targeting,promoted_object,start_time,end_time,"
                  "created_time,updated_time",
        "limit": min(limit, 100),
    }
    if status_filter != "ALL":
        params["effective_status"] = f'["{status_filter}"]'
    return await paged_get(path, params)


@mcp.tool()
async def list_ads(
    adset_id: str = "",
    status_filter: str = "ALL",
    limit: int = 100,
) -> Any:
    """List ads — for one ad set (pass adset_id) or the whole account.
    Includes creative id, status, and preview link."""
    path = f"{adset_id}/ads" if adset_id else f"{_account()}/ads"
    params = {
        "fields": "id,name,adset_id,campaign_id,status,effective_status,"
                  "creative{id,name,title,body,object_story_spec,thumbnail_url},"
                  "preview_shareable_link,created_time,updated_time",
        "limit": min(limit, 100),
    }
    if status_filter != "ALL":
        params["effective_status"] = f'["{status_filter}"]'
    return await paged_get(path, params)


@mcp.tool()
async def get_insights(
    object_id: str = "",
    level: str = "campaign",
    date_preset: str = "last_7d",
    since: str = "",
    until: str = "",
    breakdowns: str = "",
) -> Any:
    """Get performance insights (spend, impressions, clicks, CTR, CPC, CPM,
    reach, frequency, conversions/actions and cost per action).

    object_id: campaign/adset/ad/account id. Empty = default ad account.
    level: account, campaign, adset, or ad (rows are aggregated at this level).
    date_preset: today, yesterday, last_7d, last_14d, last_28d, last_30d,
        this_month, last_month, this_quarter, maximum, etc. Ignored if
        since/until are provided.
    since/until: YYYY-MM-DD custom date range (both required together).
    breakdowns: optional comma-separated, e.g. "age,gender", "publisher_platform",
        "device_platform", "region".
    """
    target = object_id or _account()
    params = {
        "level": level,
        "fields": "campaign_name,adset_name,ad_name,spend,impressions,"
                  "clicks,ctr,cpc,cpm,reach,frequency,actions,"
                  "cost_per_action_type,inline_link_clicks,"
                  "inline_link_click_ctr,date_start,date_stop",
        "limit": 100,
    }
    if since and until:
        params["time_range"] = f'{{"since":"{since}","until":"{until}"}}'
    else:
        params["date_preset"] = date_preset
    if breakdowns:
        params["breakdowns"] = breakdowns
    return await paged_get(f"{target}/insights", params)


@mcp.tool()
async def get_activity_history(
    since: str = "",
    until: str = "",
    limit: int = 50,
) -> Any:
    """Get the ad account activity log (who changed what: budget changes,
    status changes, new ads). Dates are YYYY-MM-DD."""
    params = {
        "fields": "event_time,event_type,translated_event_type,actor_name,"
                  "object_id,object_name,extra_data",
        "limit": min(limit, 100),
    }
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    return await paged_get(f"{_account()}/activities", params)


@mcp.tool()
async def list_pages() -> Any:
    """List Facebook Pages the system user can access (id, name, category)."""
    return await paged_get("me/accounts", {
        "fields": "id,name,category,link,followers_count",
        "limit": 100,
    })


@mcp.tool()
async def get_lead_forms(page_id: str) -> Any:
    """List lead-gen forms on a Facebook Page. NOTE: may fail if the
    leads_retrieval permission was unavailable when the token was minted."""
    return await paged_get(f"{page_id}/leadgen_forms", {
        "fields": "id,name,status,leads_count,created_time,questions",
        "limit": 100,
    })


@mcp.tool()
async def get_leads(form_id: str, limit: int = 50) -> Any:
    """Retrieve submitted leads for a lead form. NOTE: may fail if the
    leads_retrieval permission was unavailable when the token was minted."""
    return await paged_get(f"{form_id}/leads", {
        "fields": "id,created_time,field_data,ad_id,campaign_id",
        "limit": min(limit, 100),
    })


@mcp.tool()
async def search_interests(query: str, limit: int = 25) -> Any:
    """Search Meta's interest-targeting taxonomy (for building ad set targeting).
    Returns interest ids, names, and audience sizes."""
    return await graph("GET", "search", {
        "type": "adinterest",
        "q": query,
        "limit": min(limit, 50),
    })


# ---------------------------------------------------------------------------
# Write tools — everything defaults to PAUSED for safety
# ---------------------------------------------------------------------------

@mcp.tool()
async def create_campaign(
    name: str,
    objective: str = "OUTCOME_LEADS",
    daily_budget_cents: int = 0,
    lifetime_budget_cents: int = 0,
    status: str = "PAUSED",
    special_ad_categories: str = "NONE",
) -> Any:
    """Create a campaign (defaults to PAUSED — activate separately after review).

    objective: OUTCOME_LEADS, OUTCOME_TRAFFIC, OUTCOME_ENGAGEMENT,
        OUTCOME_AWARENESS, OUTCOME_SALES, OUTCOME_APP_PROMOTION.
    Budgets are in cents (e.g. 5000 = $50.00). Set at campaign level only if
    using CBO; otherwise leave 0 and set budget on the ad set.
    special_ad_categories: NONE, or comma-separated of HOUSING, EMPLOYMENT,
        CREDIT, ISSUES_ELECTIONS_POLITICS.
    """
    data = {
        "name": name,
        "objective": objective,
        "status": status,
        "special_ad_categories": (
            "[]" if special_ad_categories == "NONE"
            else str([c.strip() for c in special_ad_categories.split(",")]).replace("'", '"')
        ),
    }
    if daily_budget_cents:
        data["daily_budget"] = str(daily_budget_cents)
    if lifetime_budget_cents:
        data["lifetime_budget"] = str(lifetime_budget_cents)
    return await graph("POST", f"{_account()}/campaigns", data=data)


@mcp.tool()
async def create_adset(
    campaign_id: str,
    name: str,
    optimization_goal: str = "LEAD_GENERATION",
    billing_event: str = "IMPRESSIONS",
    daily_budget_cents: int = 0,
    lifetime_budget_cents: int = 0,
    targeting_json: str = '{"geo_locations":{"countries":["US"]}}',
    promoted_object_json: str = "",
    start_time: str = "",
    end_time: str = "",
    status: str = "PAUSED",
) -> Any:
    """Create an ad set under a campaign (defaults to PAUSED).

    optimization_goal: LEAD_GENERATION, LINK_CLICKS, LANDING_PAGE_VIEWS,
        OFFSITE_CONVERSIONS, REACH, IMPRESSIONS.
    Budgets in cents; omit if the campaign uses CBO.
    targeting_json: full Meta targeting spec as JSON string, e.g.
        '{"geo_locations":{"regions":[{"key":"3875"}]},"age_min":25,"age_max":65}'
    promoted_object_json: JSON, e.g. '{"page_id":"123"}' for lead gen or
        '{"pixel_id":"...","custom_event_type":"LEAD"}' for conversions.
    start_time/end_time: ISO 8601 (e.g. 2026-08-01T00:00:00-0400).
    """
    import json
    data = {
        "campaign_id": campaign_id,
        "name": name,
        "optimization_goal": optimization_goal,
        "billing_event": billing_event,
        "targeting": targeting_json,
        "status": status,
    }
    if daily_budget_cents:
        data["daily_budget"] = str(daily_budget_cents)
    if lifetime_budget_cents:
        data["lifetime_budget"] = str(lifetime_budget_cents)
    if promoted_object_json:
        data["promoted_object"] = promoted_object_json
    if start_time:
        data["start_time"] = start_time
    if end_time:
        data["end_time"] = end_time
    # validate JSON inputs early with a clear error
    try:
        json.loads(targeting_json)
        if promoted_object_json:
            json.loads(promoted_object_json)
    except json.JSONDecodeError as e:
        return {"error": True, "message": f"Invalid JSON parameter: {e}"}
    return await graph("POST", f"{_account()}/adsets", data=data)


@mcp.tool()
async def create_ad_creative(
    name: str,
    page_id: str,
    message: str,
    link: str,
    headline: str = "",
    description: str = "",
    image_url: str = "",
    call_to_action_type: str = "LEARN_MORE",
) -> Any:
    """Create a link ad creative (page post style) pointing to a landing page.

    call_to_action_type: LEARN_MORE, CONTACT_US, GET_QUOTE, SIGN_UP, CALL_NOW, etc.
    image_url: optional public image URL for the ad image.
    """
    import json
    link_data: dict = {
        "message": message,
        "link": link,
        "call_to_action": {"type": call_to_action_type, "value": {"link": link}},
    }
    if headline:
        link_data["name"] = headline
    if description:
        link_data["description"] = description
    if image_url:
        link_data["picture"] = image_url
    spec = {"page_id": page_id, "link_data": link_data}
    return await graph("POST", f"{_account()}/adcreatives", data={
        "name": name,
        "object_story_spec": json.dumps(spec),
    })


@mcp.tool()
async def create_ad(
    adset_id: str,
    name: str,
    creative_id: str,
    status: str = "PAUSED",
) -> Any:
    """Create an ad from an existing creative in an ad set (defaults to PAUSED)."""
    import json
    return await graph("POST", f"{_account()}/ads", data={
        "adset_id": adset_id,
        "name": name,
        "creative": json.dumps({"creative_id": creative_id}),
        "status": status,
    })


@mcp.tool()
async def update_budget(
    object_id: str,
    daily_budget_cents: int = 0,
    lifetime_budget_cents: int = 0,
) -> Any:
    """Update the daily or lifetime budget (in cents) of a campaign or ad set."""
    data: dict = {}
    if daily_budget_cents:
        data["daily_budget"] = str(daily_budget_cents)
    if lifetime_budget_cents:
        data["lifetime_budget"] = str(lifetime_budget_cents)
    if not data:
        return {"error": True, "message": "Provide daily_budget_cents or lifetime_budget_cents"}
    return await graph("POST", object_id, data=data)


@mcp.tool()
async def update_status(object_id: str, status: str) -> Any:
    """Pause or resume a campaign, ad set, or ad.

    status: ACTIVE, PAUSED, or ARCHIVED.
    """
    if status not in ("ACTIVE", "PAUSED", "ARCHIVED"):
        return {"error": True, "message": "status must be ACTIVE, PAUSED, or ARCHIVED"}
    return await graph("POST", object_id, data={"status": status})


@mcp.tool()
async def rename_object(object_id: str, new_name: str) -> Any:
    """Rename a campaign, ad set, or ad."""
    return await graph("POST", object_id, data={"name": new_name})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
