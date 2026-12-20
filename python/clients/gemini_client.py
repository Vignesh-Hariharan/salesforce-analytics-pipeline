import json
import time
from pathlib import Path
from typing import Dict, List, Literal

from google import genai
from google.genai import types
from PIL import Image
from pydantic import BaseModel, Field

from config import settings
from utils.error_handler import retry_on_failure, GeminiAPIError
from utils.logger import setup_logger

logger = setup_logger(__name__)

DEFAULT_MODEL = settings.GEMINI_MODEL
MAX_OUTPUT_TOKENS = 2048


class Finding(BaseModel):
    chart: int = Field(description="Chart number, 1-4, in the order the charts were given")
    title: str = Field(description="3 to 7 word label for the point")
    finding: str
    impact: str
    action: str
    severity: Literal['high', 'medium', 'low']


class Commentary(BaseModel):
    headline: str
    findings: List[Finding]
    data_caveats: List[str] = []

# Google list prices for gemini-3.5-flash-lite (standard tier), USD per 1M tokens;
# output includes thinking tokens. Used only to record an approximate spend in
# the pipeline_runs audit log.
INPUT_COST_PER_1M = 0.30
OUTPUT_COST_PER_1M = 2.50


class GeminiClient:
    def __init__(self, model_name: str = DEFAULT_MODEL, temperature: float = 0.3):
        if not settings.GEMINI_API_KEY:
            raise GeminiAPIError("GEMINI_API_KEY is not set")
        self.model_name = model_name
        self.temperature = temperature
        self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost = 0.0
        logger.info(f"Initialized Gemini client: {model_name} (temp={temperature})")

    @retry_on_failure(max_attempts=2, delay=3.0, exceptions=(GeminiAPIError,))
    def generate_insights(self, prompt: str, chart_paths: List[Path]) -> Dict:
        contents: list = [prompt]
        for chart_path in chart_paths:
            if chart_path.exists():
                contents.append(Image.open(chart_path))
                logger.info(f"Added chart to prompt: {chart_path.name}")
            else:
                logger.warning(f"Chart not found: {chart_path}")

        start = time.time()
        try:
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=self.temperature,
                    max_output_tokens=MAX_OUTPUT_TOKENS,
                    top_p=0.9,
                    # The schema guarantees the layout Slack and Asana render.
                    response_mime_type='application/json',
                    response_schema=Commentary,
                    # Reading four charts needs little reasoning; low keeps it fast and cheap.
                    thinking_config=types.ThinkingConfig(thinking_level='low'),
                ),
            )
        except Exception as e:
            logger.error(f"Gemini API call failed: {e}")
            raise GeminiAPIError(f"Insight generation failed: {e}") from e

        usage = getattr(response, "usage_metadata", None)
        if usage:
            self.input_tokens = usage.prompt_token_count or 0
            # Thinking tokens are billed as output.
            self.output_tokens = (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
            self.cost = self._calculate_cost()

        logger.info(
            f"Generated insights in {(time.time() - start) * 1000:.0f}ms | "
            f"Tokens: {self.input_tokens}->{self.output_tokens} | "
            f"Cost: ${self.cost:.4f}"
        )

        try:
            parsed = response.parsed if isinstance(response.parsed, Commentary) \
                else Commentary.model_validate(json.loads(response.text or ''))
        except Exception as e:
            raise GeminiAPIError(f"Commentary did not match the expected layout: {e}") from e
        commentary = parsed.model_dump()
        commentary['findings'] = sorted(commentary['findings'], key=lambda f: f['chart'])

        return {
            'insights': commentary,
            'input_tokens': self.input_tokens,
            'output_tokens': self.output_tokens,
            'total_tokens': self.input_tokens + self.output_tokens,
            'cost': self.cost,
            'model': self.model_name,
            'temperature': self.temperature,
        }

    def _calculate_cost(self) -> float:
        return ((self.input_tokens / 1_000_000) * INPUT_COST_PER_1M
                + (self.output_tokens / 1_000_000) * OUTPUT_COST_PER_1M)
