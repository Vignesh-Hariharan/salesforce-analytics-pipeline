from clients.slack_client import SlackClient


COMMENTARY = {
    "headline": "Pipeline is $1.4M with 19 open deals",
    "findings": [
        {"chart": 1, "title": "Mid-funnel heavy", "finding": "4 deals in Value Proposition",
         "impact": "Late stages thin", "action": "Review mid-stage deals", "severity": "medium"},
        {"chart": 2, "title": "Strong progression", "finding": "90-100% move on",
         "impact": "Healthy", "action": "Keep qualification", "severity": "low"},
    ],
    "data_caveats": ["All records created in one week"],
}


def _client():
    return SlackClient.__new__(SlackClient)


def test_blocks_put_each_chart_under_its_finding():
    blocks = _client()._build_blocks("sales-pipeline-health", {}, COMMENTARY, None, None, ["F1", "F2"])
    kinds = [b["type"] for b in blocks]
    first_finding = next(i for i, b in enumerate(blocks)
                         if b["type"] == "section" and "Mid-funnel heavy" in b.get("text", {}).get("text", ""))
    assert blocks[first_finding + 1] == {
        "type": "image", "slack_file": {"id": "F1"}, "alt_text": "Open opportunities by stage",
        "title": {"type": "plain_text", "text": "Open opportunities by stage"}}
    assert kinds.count("image") == 2
    assert any("Data notes" in e["text"] for b in blocks if b["type"] == "context" for e in b["elements"])


def test_blocks_lead_with_headline_and_severity_icons():
    blocks = _client()._build_blocks("sales-pipeline-health", {}, COMMENTARY, None, None, [])
    assert blocks[1]["text"]["text"] == "*Pipeline is $1.4M with 19 open deals*"
    texts = " ".join(b.get("text", {}).get("text", "") for b in blocks if b["type"] == "section")
    assert ":large_orange_circle: *Mid-funnel heavy*" in texts
    assert ":large_green_circle: *Strong progression*" in texts
    assert "image" not in [b["type"] for b in blocks]


def test_blocks_without_commentary_still_show_charts():
    blocks = _client()._build_blocks("revenue-forecast", {}, None, "https://app.asana.com/x", None,
                                     ["F1", None, "F3"])
    images = [b for b in blocks if b["type"] == "image"]
    assert [b["slack_file"]["id"] for b in images] == ["F1", "F3"]
    assert blocks[-1]["type"] == "actions"


def test_finding_text_keeps_special_characters():
    text = SlackClient._format_finding({"title": "Small deals", "finding": "Deals <7 days old & >$50K",
                                        "impact": "x", "action": "y", "severity": "high"})
    assert "Deals <7 days old & >$50K" in text
    assert text.startswith(":red_circle:")


def test_format_metrics_pipeline_health_uses_close_rate_and_value():
    fields = SlackClient._format_metrics(
        'sales-pipeline-health',
        {
            'total_opportunities': 42,
            'close_rate': 18.7,
            'avg_days_to_close': 33,
            'pipeline_value': 250_000,
        },
    )
    rendered = " ".join(f['text'] for f in fields)
    assert "42" in rendered
    assert "18.7%" in rendered
    assert "$250,000" in rendered


def test_format_metrics_revenue_forecast_flags_fallback_weights():
    fields = SlackClient._format_metrics(
        'revenue-forecast',
        {
            'total_pipeline': 500_000,
            'weighted_forecast': 175_000,
            'open_opps': 20,
            'at_risk_value': 40_000,
            'weights_fallback_count': 3,
        },
    )
    rendered = " ".join(f['text'] for f in fields)
    assert "fell back" in rendered
    assert "$175,000" in rendered
