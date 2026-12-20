"""Prompts for the optional chart commentary.

Each workflow describes its four charts; the shared brief says what to write.
The response layout itself is enforced by the JSON schema in
clients/gemini_client.py, so the prompt does not spell out a text format.
"""

_BRIEF = """
TASK:
Write the commentary a sales leader reads before a pipeline meeting.

- headline: the single most important takeaway across all four charts, in one
  sentence of at most 25 words, with the number that matters.
- findings: exactly one per chart, with chart set to 1-4 in the order above.
  - title: 3 to 7 words naming the point, e.g. "Late-stage deals stalling".
  - finding: what the chart shows, with the actual numbers.
  - impact: why it matters for revenue or the team.
  - action: one concrete next step someone can take this week.
  - severity: high if it puts revenue at risk now, medium if it needs attention
    this quarter, low if it is healthy or informational.
- data_caveats: say so when a chart looks like a data problem rather than a
  business result, for example every value zero, all records created in the
  same week, or groups too small to compare. Leave the list empty otherwise.

RULES:
- Use only numbers from the data summary or readable from the charts. Never
  invent a figure, a rep name or a date.
- Plain language, no filler, no markdown.
"""

PIPELINE_HEALTH_PROMPT = """You are analyzing Salesforce opportunity pipeline health data to find bottlenecks.

DATA SUMMARY:
{data_summary}

CHARTS, in order:
1. Open Opportunities by Stage (bar chart) - current distribution
2. Forward Progression by Stage (bar chart with percentages) - of the opportunities that reached each stage and have since moved on or closed, the share that moved further down the funnel
3. Average Time in Stage (bar chart in days) - average length of finished stage stints
4. Weekly New Opportunities (line chart) - new opportunities created per week over the last 12 weeks
""" + _BRIEF

REP_PERFORMANCE_PROMPT = """You are analyzing sales representative performance to find what drives wins.

DATA SUMMARY:
{data_summary}

CHARTS, in order:
1. Close Rate by Rep (bar chart) - which reps convert best
2. Average Won Deal Size by Rep (bar chart) - deal value patterns
3. Activities vs Deal Outcome (scatter plot) - activity counts for won and lost deals
4. Won vs Lost Activity Distribution (box plot) - activity patterns for won vs lost deals
""" + _BRIEF

REVENUE_FORECAST_PROMPT = """You are analyzing open pipeline to forecast revenue and flag risks.

DATA SUMMARY:
{data_summary}

CHARTS, in order:
1. Open Pipeline Summary (bar chart) - total open pipeline, value open more than 90 days, and probability-weighted pipeline
2. Stage Probability Weighting (horizontal bars) - win probability used for each stage
3. Monthly Closed-Won Revenue with Weighted Open Pipeline (line chart) - closed-won history; the weighted pipeline point has no close-date horizon, so it is not next month's revenue
4. Pipeline Age Distribution (histogram) - how long deals have been open
""" + _BRIEF

PROMPT_CONFIGS = {
    'sales-pipeline-health': {'template': PIPELINE_HEALTH_PROMPT, 'temperature': 0.3},
    'rep-performance':       {'template': REP_PERFORMANCE_PROMPT, 'temperature': 0.3},
    'revenue-forecast':      {'template': REVENUE_FORECAST_PROMPT, 'temperature': 0.3},
}


def get_prompt(workflow_type: str, data_summary: str) -> tuple:
    config = PROMPT_CONFIGS.get(workflow_type)
    if not config:
        raise ValueError(f"Unknown workflow type: {workflow_type}")
    return config['template'].format(data_summary=data_summary), config['temperature']
