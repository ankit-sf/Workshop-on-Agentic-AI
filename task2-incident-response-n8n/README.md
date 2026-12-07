# Github link: 
https://github.com/ankit-sf/Workshop-on-Agentic-AI


# ShopNow Incident Response Agent (Task 2, n8n)

An n8n workflow that tells the front desk which team should handle a production incident and what to do first.

## Files

- `workflow/shopnow_incident_response.json`: importable n8n workflow export
- `sheet/team_directory.csv`, `sheet/incident_history.csv`: data for the two Google Sheet tabs

## Setup

1. Create a Google Sheet named "ShopNow Support Data". Create two tabs, **Team Directory** and **Incident History**. Import each CSV into its tab with the first row as headers.
2. In n8n, create credentials: an **OpenAI** API key and a **Google Sheets OAuth2** account.
3. Import `workflow/shopnow_incident_response.json` (Workflow > Import from file).
4. Replace the placeholders:
   - `REPLACE_OPENAI_CRED`: select your OpenAI credential on the **OpenAI Chat Model** node.
   - `REPLACE_GOOGLE_CRED`: select your Google Sheets credential on both **Tool** nodes.
   - `REPLACE_SHEET_ID`: paste the Google Sheet ID on both **Tool** nodes.
5. Edit the **1 Input Collection** node values, or set them in the Manual Trigger's input. Then click **Execute workflow**.

## Flow

1. **Manual Trigger** and **1 Input Collection**: error_summary, specific_error, users_affected, minutes_since_start.
2. **2 Redact Sensitive Text** (Code): masks emails, phone numbers, card-like numbers and long token strings.
3. **3 Context Enrichment** (Code): derives `severity_hint` and `urgency`.
   - Severity high: 500 or more users affected, or payment or money words.
   - Severity medium: 50 or more users affected, or a specific error is shown.
   - Urgency prolonged: 60 or more minutes. Ongoing: 15 or more minutes. Otherwise new.
4. **4 Incident Routing Agent** (AI Agent): uses the OpenAI model and two Google Sheets tools.
   - `team_directory_lookup`: team ownership and contacts.
   - `incident_history_lookup`: past incidents and resolving teams. It is called only when symptoms may match.
5. **Read Team Directory** and **Read Incident History** (Google Sheets) run after the agent. **Collect Sheet Data** passes their rows to the checks.
6. **5 Output Checks** (Code): team names, contacts and incident IDs are checked against the sheet rows, not hardcoded lists. Primary team must be an exact Team Directory name, and the contact must match its on-call contact. High severity needs an immediate action. Incident ID must be `None` or a real ID from the history.
7. **Checks Passed?** and **Retry Counter**: on failure, the reason is sent back to the agent. It gets at most two retries. Then **Manual Routing Message** says the incident needs a person.
8. **6 Decision Validation** (Code): checks that the first action fits the severity and the tone fits the urgency.
9. **7 Final Summary** (Code): plain-language output for the front desk.

## Test inputs

| Scenario | error_summary | specific_error | users_affected | minutes_since_start | Expected |
|---|---|---|---|---|---|
| Payments incident (matches INC-101) | Checkout fails at payment for many customers | Something went wrong | 800 | 20 | Payments backend, INC-101 cited, immediate action |
| Search incident (matches INC-064) | Search returns nothing for common products | | 120 | 5 | Catalog and search, INC-064 cited |
| No match | Customer reports a broken profile avatar | | 2 | 90 | Catalog and search or no clear owner, matched ID None, no history invented |

Changing the inputs changes the team and the first action.
{
  "error_summary": "Search returns nothing for common products",
  "specific_error": "",
  "users_affected": "120",
  "minutes_since_start": 5
}

{
  "error_summary": "Search returns nothing for common products",
  "specific_error": "",
  "users_affected": "120",
  "minutes_since_start": 5
}

