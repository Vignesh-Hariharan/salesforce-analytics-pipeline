import argparse
import html
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional
import os

from clients.asana_client import AsanaClient
from clients.slack_client import SlackClient
from config import settings
from utils.chart_cleanup import cleanup_old_charts
from utils.error_handler import PipelineException
from utils.logger import setup_logger

logger = setup_logger(__name__)

VALID_WORKFLOW_TYPES = ('sales-pipeline-health', 'rep-performance', 'revenue-forecast')


def run_workflow(workflow_type: str,
                 asana_task_gid: Optional[str] = None,
                 asana_task_url: Optional[str] = None):
    if workflow_type not in VALID_WORKFLOW_TYPES:
        raise ValueError(
            f"Invalid workflow type: {workflow_type!r}. "
            f"Must be one of {VALID_WORKFLOW_TYPES}"
        )

    run_id = f"{workflow_type}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}"
    logger.info(f"Orchestrator starting: {workflow_type} ({run_id})")

    try:
        result = _dispatch(workflow_type, run_id, asana_task_gid or '')

        SlackClient().send_notification(
            workflow_type=workflow_type,
            metrics=result['metrics'],
            insights=result['insights'],
            asana_task_url=asana_task_url,
            asana_note=None if settings.is_asana_configured()
                      else 'Asana integration not configured — task updates skipped.',
            chart_paths=result['chart_paths'],
        )

        if asana_task_gid:
            _update_asana_task(asana_task_gid, workflow_type, run_id, result)

        cleanup_old_charts(days_to_keep=7)
        logger.info(f"Workflow {workflow_type} completed")
        return result

    except Exception as e:
        logger.error(f"Workflow {workflow_type} failed: {e}")
        raise PipelineException(f"Workflow failed: {e}") from e


def _dispatch(workflow_type: str, run_id: str, asana_task_gid: str = ''):
    if workflow_type == 'sales-pipeline-health':
        from workflows.pipeline_health import run_workflow as run
    elif workflow_type == 'rep-performance':
        from workflows.rep_performance import run_workflow as run
    elif workflow_type == 'revenue-forecast':
        from workflows.revenue_forecast import run_workflow as run
    else:
        raise ValueError(f"Unknown workflow type: {workflow_type!r}")
    return run(run_id, asana_task_gid)


def _update_asana_task(task_gid: str, workflow_type: str, run_id: str, result: dict) -> None:
    if not settings.is_asana_configured():
        logger.warning("Asana task GID provided but Asana not configured")
        return

    try:
        client = AsanaClient()
        info = client.get_task_info(task_gid)
        if info and info.get('completed'):
            logger.info(f"Asana task {task_gid} already complete; skipping update")
            return

        attached = 0
        for chart_path_str in result['chart_paths']:
            chart_path = Path(chart_path_str)
            if chart_path.exists():
                if client.upload_attachment(task_gid, chart_path):
                    attached += 1

        client.add_comment(task_gid, _build_asana_comment(workflow_type, run_id, result, attached), html=True)
        client.move_to_complete(task_gid)
        logger.info(f"Asana task {task_gid} updated and marked complete")
    except Exception as e:
        # Asana failures shouldn't fail the whole pipeline; we've already
        # delivered to Slack and logged to Snowflake.
        logger.warning(f"Failed to update Asana task {task_gid}: {e}")


def _build_asana_comment(workflow_type: str, run_id: str, result: dict, attached: int) -> str:
    """Asana rich-text comment: headline, one bullet per chart, data notes."""
    from clients.slack_client import CHART_TITLES, WORKFLOW_TITLES

    def esc(text) -> str:
        return html.escape(str(text), quote=False)

    title = WORKFLOW_TITLES.get(workflow_type, workflow_type.replace('-', ' ').title())
    commentary = result.get('insights') or {}
    parts = [f"<body><strong>{esc(title)}</strong>"]
    if commentary.get('headline'):
        parts.append(f"\n{esc(commentary['headline'])}")
    charts = (f"{attached} chart{'s' if attached != 1 else ''} attached" if attached
              else "No charts attached")
    parts.append(f"\n\n<em>Records: {result['records_processed']} | Run: {esc(run_id)} | {charts}</em>")

    findings = commentary.get('findings') or []
    if findings:
        chart_titles = CHART_TITLES.get(workflow_type, [])
        parts.append("<ul>")
        for f in findings:
            n = f.get('chart', 0)
            chart = chart_titles[n - 1] if 0 < n <= len(chart_titles) else f"Chart {n}"
            parts.append(
                f"<li><strong>{esc(f.get('title', ''))}</strong> ({esc(f.get('severity', ''))}, "
                f"{esc(chart)})\n{esc(f.get('finding', ''))}\n"
                f"<strong>Impact:</strong> {esc(f.get('impact', ''))}\n"
                f"<strong>Action:</strong> {esc(f.get('action', ''))}</li>")
        parts.append("</ul>")

    caveats = commentary.get('data_caveats') or []
    if caveats:
        parts.append("<strong>Data notes</strong><ul>"
                     + "".join(f"<li>{esc(c)}</li>" for c in caveats) + "</ul>")

    stats = result.get('gemini_stats') or {}
    if stats.get('tokens'):
        parts.append(f"<em>LLM commentary: {stats['tokens']} tokens (${stats['cost']:.4f}).</em>\n")
    parts.append("Full report posted to Slack.</body>")
    return "".join(parts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run a Salesforce analytics workflow locally.")
    parser.add_argument(
        "workflow_type",
        choices=VALID_WORKFLOW_TYPES,
        help="Which analysis to run",
    )
    parser.add_argument("asana_task_gid", nargs="?", default=None)
    parser.add_argument("asana_task_url", nargs="?", default=None)
    parser.add_argument(
        "--skip-ai",
        action="store_true",
        help="Skip optional LLM chart commentary even when GEMINI_API_KEY is set",
    )
    args = parser.parse_args()

    if args.skip_ai:
        os.environ["SKIP_AI"] = "1"

    try:
        outcome = run_workflow(args.workflow_type, args.asana_task_gid, args.asana_task_url)
        print(f"SUCCESS: {outcome['status']}")
        sys.exit(0)
    except Exception as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)
