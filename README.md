# Meta Ads MCP Server

Custom MCP server exposing the Meta Marketing API as tools for Claude,
so Claude can monitor performance, manage budgets, and build campaigns
for your Facebook Ads.

## Endpoint

Streamable HTTP at `https://<your-domain>/mcp` — add this as a custom
connector in Claude Settings.

## Environment variables

| Variable | Value |
|---|---|
| `META_ACCESS_TOKEN` | System-user token (from Business Manager) |
| `META_AD_ACCOUNT_ID` | `act_<your_ad_account_id>` |
| `PORT` | Set automatically by Railway |

## Tools

Read: `get_account_info`, `list_campaigns`, `list_adsets`, `list_ads`,
`get_insights`, `get_activity_history`, `list_pages`, `get_lead_forms`,
`get_leads`, `search_interests`

Write (all creation defaults to **PAUSED**): `create_campaign`,
`create_adset`, `create_ad_creative`, `create_ad`, `update_budget`,
`update_status`, `rename_object`

## Deploy (Railway)

1. New project → Deploy from GitHub repo (or paste this repo's URL)
2. Add the two env vars above
3. Settings → Networking → Generate Domain
4. Connector URL = `https://<domain>/mcp`
