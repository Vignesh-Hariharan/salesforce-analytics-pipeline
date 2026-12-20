import time
from pathlib import Path
from typing import Dict, List, Optional

import requests

from config import settings
from utils.error_handler import retry_on_failure, SlackAPIError
from utils.logger import setup_logger

logger = setup_logger(__name__)

SLACK_API = 'https://slack.com/api'

WORKFLOW_TITLES = {
    'sales-pipeline-health': 'Pipeline Health Report',
    'rep-performance':       'Sales Rep Performance Report',
    'revenue-forecast':      'Revenue Forecast Report',
}

# Chart order matches the chart_paths each workflow returns and the prompts.
CHART_TITLES = {
    'sales-pipeline-health': ['Open opportunities by stage', 'Forward progression by stage',
                              'Average time in stage', 'Weekly new opportunities'],
    'rep-performance':       ['Close rate by rep', 'Average won deal size by rep',
                              'Activities vs deal outcome', 'Won vs lost activity distribution'],
    'revenue-forecast':      ['Open pipeline summary', 'Stage probability weighting',
                              'Monthly closed-won revenue', 'Pipeline age distribution'],
}

SEVERITY_ICON = {'high': ':red_circle:', 'medium': ':large_orange_circle:', 'low': ':large_green_circle:'}


class SlackClient:
    """Posts the report to Slack.

    With SLACK_BOT_TOKEN and SLACK_CHANNEL_ID set, the charts are uploaded to
    Slack (private to the workspace) and each one is shown above its finding.
    Otherwise the report goes to the incoming webhook as text, since webhooks
    cannot carry files.
    """

    def __init__(self):
        self.webhook_url = settings.SLACK_WEBHOOK_URL
        self.bot_token = settings.SLACK_BOT_TOKEN
        self.channel_id = settings.SLACK_CHANNEL_ID

    @retry_on_failure(max_attempts=3, delay=2.0, exceptions=(requests.RequestException,))
    def send_notification(self, workflow_type: str, metrics: Dict, insights: Optional[Dict],
                          asana_task_url: Optional[str] = None,
                          asana_note: Optional[str] = None,
                          chart_paths: Optional[List[str]] = None) -> bool:
        start = time.time()
        try:
            posted = False
            if self.bot_token and self.channel_id:
                try:
                    file_ids = self._upload_charts(workflow_type, chart_paths or [])
                    blocks = self._build_blocks(workflow_type, metrics, insights,
                                                asana_task_url, asana_note, file_ids)
                    self._post_message(blocks, self._fallback_text(workflow_type, insights))
                    posted = True
                except SlackAPIError as e:
                    if not self.webhook_url:
                        raise
                    logger.warning(f"Bot post failed ({e}); sending the text report to the webhook")
            if not posted:
                blocks = self._build_blocks(workflow_type, metrics, insights,
                                            asana_task_url, asana_note, [])
                response = requests.post(self.webhook_url, json={'blocks': blocks}, timeout=10)
                if response.status_code != 200:
                    logger.error(f"Slack rejected payload ({response.status_code}): {response.text}")
                    response.raise_for_status()
        except requests.RequestException:
            raise
        except Exception as e:
            logger.error(f"Slack notification failed: {e}")
            raise SlackAPIError(f"Slack notification failed: {e}")
        logger.info(f"Slack notification sent in {(time.time() - start) * 1000:.0f}ms")
        return True

    # --- Slack Web API -----------------------------------------------------

    def _api(self, method: str, **kwargs) -> Dict:
        response = requests.post(f"{SLACK_API}/{method}", timeout=30,
                                 headers={'Authorization': f'Bearer {self.bot_token}'}, **kwargs)
        response.raise_for_status()
        body = response.json()
        if not body.get('ok'):
            raise SlackAPIError(f"{method} failed: {body.get('error')}")
        return body

    def _upload_charts(self, workflow_type: str, chart_paths: List[str]) -> List[Optional[str]]:
        """Upload each chart without sharing it to a channel; return file ids in order.

        A chart that fails to upload is left out of the message rather than
        failing the report.
        """
        titles = CHART_TITLES.get(workflow_type, [])
        file_ids: List[Optional[str]] = []
        for i, path_str in enumerate(chart_paths):
            path = Path(path_str)
            try:
                data = path.read_bytes()
                ticket = self._api('files.getUploadURLExternal',
                                   data={'filename': path.name, 'length': len(data)})
                requests.post(ticket['upload_url'], data=data, timeout=60).raise_for_status()
                title = titles[i] if i < len(titles) else path.stem
                self._api('files.completeUploadExternal',
                          json={'files': [{'id': ticket['file_id'], 'title': title}]})
                file_ids.append(ticket['file_id'])
            except Exception as e:
                logger.warning(f"Chart upload to Slack failed for {path.name}: {e}")
                file_ids.append(None)
        return file_ids

    def _post_message(self, blocks: list, text: str) -> None:
        # Slack can reject an image block for a file it is still processing;
        # wait briefly and retry before giving up.
        for attempt in range(5):
            try:
                self._api('chat.postMessage',
                          json={'channel': self.channel_id, 'text': text, 'blocks': blocks})
                return
            except SlackAPIError as e:
                if 'invalid_blocks' not in str(e) or attempt == 4:
                    raise
                time.sleep(2)

    # --- Message layout ----------------------------------------------------

    @staticmethod
    def _fallback_text(workflow_type: str, insights: Optional[Dict]) -> str:
        title = WORKFLOW_TITLES.get(workflow_type, 'Analytics Report')
        headline = (insights or {}).get('headline')
        return f"{title}: {headline}" if headline else title

    def _build_blocks(self, workflow_type: str, metrics: Dict, insights: Optional[Dict],
                      asana_task_url: Optional[str], asana_note: Optional[str],
                      file_ids: List[Optional[str]]) -> list:
        insights = insights or {}
        titles = CHART_TITLES.get(workflow_type, [])
        blocks = [{'type': 'header', 'text': {'type': 'plain_text', 'emoji': True,
                   'text': f":bar_chart: {WORKFLOW_TITLES.get(workflow_type, 'Analytics Report')}"}}]

        if insights.get('headline'):
            blocks.append({'type': 'section',
                           'text': {'type': 'mrkdwn', 'text': f"*{insights['headline']}*"}})
        blocks.append({'type': 'section', 'fields': self._format_metrics(workflow_type, metrics)})
        if asana_note:
            blocks.append({'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': asana_note}]})
        blocks.append({'type': 'divider'})

        findings = {f.get('chart'): f for f in insights.get('findings') or []}
        for i in range(max(len(file_ids), len(findings))):
            finding = findings.get(i + 1)
            title = titles[i] if i < len(titles) else f"Chart {i + 1}"
            if finding:
                blocks.append({'type': 'section',
                               'text': {'type': 'mrkdwn', 'text': self._format_finding(finding)}})
            file_id = file_ids[i] if i < len(file_ids) else None
            if file_id:
                blocks.append({'type': 'image', 'slack_file': {'id': file_id}, 'alt_text': title,
                               'title': {'type': 'plain_text', 'text': title}})
            if finding or file_id:
                blocks.append({'type': 'divider'})

        caveats = insights.get('data_caveats') or []
        if caveats:
            text = ':warning: *Data notes*\n' + '\n'.join(f"• {c}" for c in caveats)
            blocks.append({'type': 'context', 'elements': [{'type': 'mrkdwn', 'text': text}]})

        if asana_task_url:
            blocks.append({'type': 'actions', 'elements': [{
                'type': 'button', 'style': 'primary', 'url': asana_task_url,
                'text': {'type': 'plain_text', 'text': 'Open the Asana task'}}]})
        elif not file_ids:
            blocks.append({'type': 'context', 'elements': [{
                'type': 'mrkdwn', 'text': 'No Asana task is attached to this run.'}]})
        return blocks

    @staticmethod
    def _format_finding(finding: Dict) -> str:
        icon = SEVERITY_ICON.get(finding.get('severity'), ':white_circle:')
        return (f"{icon} *{finding.get('title', '')}*\n"
                f"{finding.get('finding', '')}\n"
                f"*Impact:* {finding.get('impact', '')}\n"
                f"*Action:* {finding.get('action', '')}")

    @staticmethod
    def _format_metrics(workflow_type: str, metrics: Dict) -> list:
        if workflow_type == 'sales-pipeline-health':
            return [
                _field('Total opportunities', metrics.get('total_opportunities', 0)),
                _field('Close rate',          f"{metrics.get('close_rate', 0):.1f}%"),
                _field('Avg days to close',   _days(metrics.get('avg_days_to_close'))),
                _field('Pipeline value',      f"${metrics.get('pipeline_value', 0):,.0f}"),
            ] + ([_field('Date issues', f"{metrics['closed_before_created']} closed before created")]
                 if metrics.get('closed_before_created') else [])
        if workflow_type == 'rep-performance':
            return [
                _field('Reps analyzed',  metrics.get('reps_count', 0)),
                _field('Top close rate', f"{metrics.get('top_close_rate', 0):.1f}%"),
                _field('Avg deal size',  f"${metrics.get('avg_deal_size', 0):,.0f}"),
                _field('Avg activities', f"{metrics.get('avg_activities', 0):.1f}"),
            ]
        if workflow_type == 'revenue-forecast':
            fields = [
                _field('Pipeline value',     f"${metrics.get('total_pipeline', 0):,.0f}"),
                _field('Weighted forecast',  f"${metrics.get('weighted_forecast', 0):,.0f}"),
                _field('Open opps',          metrics.get('open_opps', 0)),
                _field('At risk (>90 days)', f"${metrics.get('at_risk_value', 0):,.0f}"),
            ]
            fallback = metrics.get('weights_fallback_count', 0)
            if fallback:
                fields.append(_field(
                    'Stage weights',
                    f"{fallback} fell back to default (insufficient history)",
                ))
            return fields
        return []


def _days(value) -> str:
    return "n/a" if value is None else f"{value:.0f}"


def _field(label: str, value) -> Dict:
    return {'type': 'mrkdwn', 'text': f"*{label}:* {value}"}
