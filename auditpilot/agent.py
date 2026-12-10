"""AuditPilot root agent and conditional audit orchestration."""

from collections.abc import AsyncGenerator
import json

from dotenv import load_dotenv
from pathlib import Path

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.agents.parallel_agent import ParallelAgent
from google.adk.events.event import Event
from google.genai import types

load_dotenv(Path(__file__).with_name(".env"))

from .callbacks import install_audit_callbacks
from .agents.anomaly import anomaly_agent
from .agents.intake import LOAD_STATUS_KEY
from .agents.intake import TRIAL_BALANCE_STATUS_KEY
from .agents.intake import intake_agent
from .agents.policy import policy_agent
from .agents.ratio import ratio_agent
from .agents.report import report_agent
from .agents.risk import risk_agent
from .agents.skeptic import verification_loop
from .agents.vendor import vendor_agent


class AuditLeadAgent(BaseAgent):
    """Run intake first and control subsequent audit stages."""

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:

        memo_status = ctx.session.state.get("audit_memo_status")

        if (
            memo_status in {"DRAFT", "FINAL"}
            and self._is_signoff_request(ctx)
        ):
            async for event in report_agent.run_async(ctx):
                yield event

                if ctx.should_pause_invocation(event):
                    return

            return

        for index, sub_agent in enumerate(self.sub_agents):

            # Intake must run before every other audit stage.
            if index > 0 and not self._intake_passed(ctx):

                # Explain validation failure instead of silently stopping.
                if index == 1:
                    message = self._validation_failure_message(ctx)

                    yield Event(
                        author=self.name,
                        content=types.Content(
                            role="assistant",
                            parts=[types.Part(text=message)],
                        ),
                    )

                return

            async for event in sub_agent.run_async(ctx):
                yield event

                if ctx.should_pause_invocation(event):
                    return

    @staticmethod
    def _intake_passed(ctx: InvocationContext) -> bool:
        """Return True only when both intake checks passed."""

        return (
            ctx.session.state.get(
                f"{LOAD_STATUS_KEY}:{ctx.invocation_id}"
            )
            == "PASSED"
            and ctx.session.state.get(
                f"{TRIAL_BALANCE_STATUS_KEY}:{ctx.invocation_id}"
            )
            == "PASSED"
        )

    @staticmethod
    def _validation_failure_message(
        ctx: InvocationContext,
    ) -> str:
        """Create a readable report from the intake agent's tool results."""

        profile = ctx.session.state.get("data_profile")

        if isinstance(profile, str):
            try:
                profile = json.loads(profile)
            except json.JSONDecodeError:
                profile = {}

        if not isinstance(profile, dict):
            profile = {}

        tool_results = profile.get("tool_results", {})

        if not isinstance(tool_results, dict):
            tool_results = {}

        lines = [
            "# AuditPilot — Intake Validation Report",
            "",
            "**Overall status: FAILED**",
            "",
            "The intake validation did not pass.",
            "The full audit workflow was stopped to preserve audit controls.",
            "",
            "## Validation Results",
            "",
        ]

        for tool_name in ("load_ledger", "check_trial_balance"):

            result = tool_results.get(tool_name, {})

            if not isinstance(result, dict):
                result = {}

            status = result.get("status", "UNKNOWN")

            lines.append(f"### {tool_name}")
            lines.append("")
            lines.append(f"- Status: **{status}**")

            reasons = result.get("reasons", [])

            if isinstance(reasons, list) and reasons:
                lines.append("- Issues:")

                for reason in reasons:
                    lines.append(f"  - {reason}")

            stats = result.get("stats", {})

            if isinstance(stats, dict) and stats:
                lines.append("")
                lines.append("**Validation details:**")
                lines.append("")

                lines.append(
                    "```json\n"
                    + json.dumps(
                        stats,
                        indent=2,
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n```"
                )

            lines.append("")

        overall_reasons = profile.get("reasons", [])

        if isinstance(overall_reasons, list) and overall_reasons:
            lines.extend(
                [
                    "## Overall Issues",
                    "",
                ]
            )

            for reason in overall_reasons:
                lines.append(f"- {reason}")

            lines.append("")

        lines.extend(
            [
                "## Audit Execution Status",
                "",
                "- Intake validation: Completed",
                "- Specialist agents: Not executed",
                "- Risk scoring: Not executed",
                "- Skeptical verification: Not executed",
                "- Audit memo generation: Not executed",
                "",
                "## Required Action",
                "",
                "Review the reported validation issues and correct or "
                "reconcile the source records through the approved process. "
                "Then run the audit again.",
                "",
                "**Important:** No complete audit conclusion has been produced.",
            ]
        )

        return "\n".join(lines)

    @staticmethod
    def _is_signoff_request(ctx: InvocationContext) -> bool:
        if ctx.user_content is None:
            return False

        message = "\n".join(
            part.text
            for part in ctx.user_content.parts or []
            if part.text
        ).strip().upper()

        return message in {
            "APPROVE",
            "REQUEST CHANGES",
            "REJECT",
        }


specialists = ParallelAgent(
    name="specialists",
    description=(
        "Runs the anomaly, vendor, ratio, and policy specialists in parallel."
    ),
    sub_agents=[
        anomaly_agent,
        vendor_agent,
        ratio_agent,
        policy_agent,
    ],
)


audit_lead = AuditLeadAgent(
    name="audit_lead",
    description=(
        "Runs intake validation, specialists, risk scoring, skeptical "
        "verification, and audit memo generation."
    ),
    sub_agents=[
        intake_agent,
        specialists,
        risk_agent,
        verification_loop,
        report_agent,
    ],
)


root_agent = audit_lead

install_audit_callbacks(root_agent)
