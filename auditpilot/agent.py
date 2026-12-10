"""AuditPilot root agent and conditional audit orchestration."""

from collections.abc import AsyncGenerator
import json
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.agents.parallel_agent import ParallelAgent
from google.adk.events.event import Event
from google.genai import types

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
        self,
        ctx: InvocationContext,
    ) -> AsyncGenerator[Event, None]:

        memo_status = ctx.session.state.get("audit_memo_status")

        # Handle sign-off requests without rerunning the audit.
        if (
            memo_status in {"DRAFT", "FINAL"}
            and self._is_signoff_request(ctx)
        ):
            async for event in report_agent.run_async(ctx):
                yield event

                if ctx.should_pause_invocation(event):
                    return

            return

        # Run intake first, then stop if validation fails.
        for index, sub_agent in enumerate(self.sub_agents):

            if index > 0 and not self._intake_passed(ctx):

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

        load_status = ctx.session.state.get(
            f"{LOAD_STATUS_KEY}:{ctx.invocation_id}"
        )

        trial_balance_status = ctx.session.state.get(
            f"{TRIAL_BALANCE_STATUS_KEY}:{ctx.invocation_id}"
        )

        return (
            load_status == "PASSED"
            and trial_balance_status == "PASSED"
        )

    @staticmethod
    def _get_tool_results(
        profile: dict[str, Any],
    ) -> dict[str, dict[str, Any]]:
        """Normalize tool results into a dictionary."""

        raw_results = profile.get("tool_results", {})

        if isinstance(raw_results, list):
            results = {
                item["test"]: item
                for item in raw_results
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("test"), str)
                )
            }

        elif isinstance(raw_results, dict):
            results = raw_results

        else:
            results = {}

        return {
            name: result
            for name, result in results.items()
            if isinstance(name, str)
            and isinstance(result, dict)
        }

    @staticmethod
    def _validation_failure_message(
        ctx: InvocationContext,
    ) -> str:
        """Create a readable report using ADK state and tool results."""

        profile = ctx.session.state.get("data_profile", {})

        if isinstance(profile, str):
            try:
                profile = json.loads(profile)
            except (json.JSONDecodeError, TypeError):
                profile = {}

        if not isinstance(profile, dict):
            profile = {}

        tool_results = AuditLeadAgent._get_tool_results(profile)

        status_keys = {
            "load_ledger": LOAD_STATUS_KEY,
            "check_trial_balance": TRIAL_BALANCE_STATUS_KEY,
        }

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

        for tool_name, status_key in status_keys.items():

            result = tool_results.get(tool_name, {})

            # Read the complete result saved directly by the intake tool.
            saved_result = ctx.session.state.get(
                f"{status_key}_result:{ctx.invocation_id}"
            )

            if isinstance(saved_result, dict):
                result = saved_result

            if not isinstance(result, dict):
                result = {}

            # The saved state status is authoritative.
            state_status = ctx.session.state.get(
                f"{status_key}:{ctx.invocation_id}"
            )

            result_status = result.get("status")

            status = (
                state_status
                or result_status
                or "NOT_RECORDED"
            )

            lines.extend([
                f"### {tool_name}",
                "",
                f"- Status: **{status}**",
            ])

            reasons = result.get("reasons", [])

            if isinstance(reasons, list) and reasons:
                lines.append("- Issues:")

                for reason in reasons:
                    lines.append(f"  - {reason}")

            stats = result.get("stats", {})

            if isinstance(stats, dict) and stats:
                lines.extend([
                    "",
                    "**Validation details:**",
                    "",
                    "```json",
                    json.dumps(
                        stats,
                        indent=2,
                        ensure_ascii=False,
                        default=str,
                    ),
                    "```",
                ])

            notes = result.get("notes", [])

            if isinstance(notes, list) and notes:
                lines.extend([
                    "",
                    "**Notes:**",
                ])

                for note in notes:
                    lines.append(f"- {note}")

            if not result:
                lines.extend([
                    "",
                    "Tool result details were not available "
                    "in the saved intake profile.",
                ])

            lines.append("")

        overall_reasons = profile.get("reasons", [])

        if isinstance(overall_reasons, list) and overall_reasons:
            lines.extend([
                "## Overall Issues",
                "",
            ])

            for reason in overall_reasons:
                lines.append(f"- {reason}")

            lines.append("")

        lines.extend([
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
            "Review the reported validation issues and reconcile "
            "the source records through the approved process. "
            "Then run the audit again.",
            "",
            "**Important:** No complete audit conclusion has been produced.",
        ])

        return "\n".join(lines)

    @staticmethod
    def _is_signoff_request(
        ctx: InvocationContext,
    ) -> bool:
        """Check whether the user submitted a memo sign-off decision."""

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
