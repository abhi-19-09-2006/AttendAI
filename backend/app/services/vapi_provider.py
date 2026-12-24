"""
Vapi.ai voice provider implementation.
"""
from typing import Dict, Any, Optional
import httpx
import re
from datetime import datetime

from app.core.config import settings
from app.core.logging import get_logger
from app.services.voice_provider import (
    VoiceProvider,
    CallContext,
    CallResult,
    CallStatusResult
)

logger = get_logger("vapi_provider")


def normalize_phone_to_e164(phone: str, default_country_code: str = "+91") -> str:
    """
    Normalize phone number to E.164 format for Vapi API.
    
    Vapi requires customer.number in E.164 format: +<country_code><number>
    
    Args:
        phone: Phone number in various formats
        default_country_code: Country code to prepend if not present (default: +91 for India)
    
    Returns:
        E.164 formatted phone number
        
    Raises:
        ValueError: If phone number is clearly invalid
        
    Examples:
        >>> normalize_phone_to_e164("9876543210")
        "+919876543210"
        >>> normalize_phone_to_e164("+919876543210")
        "+919876543210"
        >>> normalize_phone_to_e164("09876543210")
        "+919876543210"
    """
    # Remove all non-digit characters except leading +
    cleaned = re.sub(r'[^\d+]', '', phone)
    
    # Check for clearly invalid numbers
    if not cleaned or len(cleaned) < 10:
        raise ValueError(f"Invalid phone number: {phone}")
    
    # Already in E.164 format
    if cleaned.startswith('+'):
        return cleaned
    
    # Remove leading 0 (common in India)
    if cleaned.startswith('0'):
        cleaned = cleaned[1:]
    
    # Add default country code
    return f"{default_country_code}{cleaned}"


class VapiProvider(VoiceProvider):
    """Vapi.ai implementation of voice calling provider."""

    def __init__(self):
        self.api_key = settings.VAPI_API_KEY
        self.base_url = settings.VAPI_BASE_URL
        self.phone_number_id = settings.VAPI_PHONE_NUMBER_ID
        self.assistant_id = settings.VAPI_ASSISTANT_ID if hasattr(settings, 'VAPI_ASSISTANT_ID') else None

        self.headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }

    async def create_call(self, context: CallContext) -> CallResult:
        """
        Initiate a call via Vapi.

        Uses a reusable assistant configuration and passes student-specific
        data via assistant overrides and metadata for correlation.
        """

        # Build assistant configuration with dynamic student context
        assistant_config = self._build_assistant_config(context)

        # Normalize phone number to E.164 format
        try:
            normalized_phone = normalize_phone_to_e164(context.phone_number)
        except ValueError as e:
            logger.error(f"Invalid phone number for Vapi call: {e}")
            raise

        payload = {
            "phoneNumberId": self.phone_number_id,
            "customer": {
                "number": normalized_phone
            },
            # assistantId/assistantOverrides are top-level fields in Vapi's
            # create-call body; an inline configuration goes under "assistant"
            **(assistant_config if self.assistant_id else {"assistant": assistant_config}),
            # Store correlation ID in metadata for webhook identification
            "metadata": {
                "correlation_id": context.correlation_id,
                "student_name": context.student_name,
                "absence_date": context.absence_date
            }
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    f"{self.base_url}/call",
                    headers=self.headers,
                    json=payload
                )
                response.raise_for_status()
                data = response.json()

                logger.info(
                    f"Vapi call initiated: {data.get('id')} for {context.student_name} "
                    f"(correlation_id: {context.correlation_id})"
                )

                return CallResult(
                    provider_call_id=data.get("id"),
                    status=data.get("status", "queued"),
                    initiated_at=datetime.utcnow(),
                    metadata=data
                )

        except httpx.HTTPStatusError as e:
            logger.error(f"Vapi API error: {e.response.status_code} - {e.response.text}")
            raise
        except Exception as e:
            logger.error(f"Failed to create Vapi call: {str(e)}")
            raise

    async def get_call_status(self, provider_call_id: str) -> CallStatusResult:
        """Get call status from Vapi."""

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(
                    f"{self.base_url}/call/{provider_call_id}",
                    headers=self.headers
                )
                response.raise_for_status()
                data = response.json()

                # Extract transcript if available
                transcript = self._extract_transcript(data)

                return CallStatusResult(
                    provider_call_id=provider_call_id,
                    status=data.get("status", "unknown"),
                    duration_seconds=data.get("duration"),
                    ended_at=self._parse_datetime(data.get("endedAt")),
                    transcript=transcript,
                    metadata=data
                )

        except Exception as e:
            logger.error(f"Failed to get call status: {str(e)}")
            raise

    async def cancel_call(self, provider_call_id: str) -> bool:
        """Cancel an ongoing call."""

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.delete(
                    f"{self.base_url}/call/{provider_call_id}",
                    headers=self.headers
                )
                response.raise_for_status()
                logger.info(f"Cancelled Vapi call: {provider_call_id}")
                return True

        except Exception as e:
            logger.error(f"Failed to cancel call: {str(e)}")
            return False

    def parse_webhook_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse Vapi webhook payload to standard format.

        Vapi's end-of-call-report nests the call object under message:
          payload.message.call.metadata.correlation_id
          payload.message.transcript

        Older/status-update events may use a top-level call object:
          payload.call.metadata.correlation_id

        Both layouts are supported via fallback.
        """

        message = payload.get("message", {})
        # Real end-of-call-report: call is under message; fallback for status-update/legacy
        call_data = message.get("call") or payload.get("call", {})
        artifact = message.get("artifact") or {}

        # Extract correlation ID from metadata
        metadata = call_data.get("metadata") or {}
        correlation_id = metadata.get("correlation_id")

        messages = artifact.get("messages") or call_data.get("messages") or []
        transcript = (
            message.get("transcript")
            or artifact.get("transcript")
            or call_data.get("transcript")
            or payload.get("transcript")
            or (self._format_messages(messages) if messages else None)
        )

        # status-update carries the new status on the message, and
        # end-of-call-report carries the outcome in endedReason
        status = message.get("status") or call_data.get("status")
        ended_reason = message.get("endedReason")
        if message.get("type") == "end-of-call-report" and ended_reason:
            parent_spoke = any(m.get("role") == "user" for m in messages) or (
                "User:" in (transcript or "")
            )
            status = self._status_from_ended_reason(ended_reason, parent_spoke)

        return {
            "correlation_id": correlation_id,
            "provider_call_id": call_data.get("id"),
            "status": status,
            "ended_reason": ended_reason,
            "event_type": message.get("type"),
            "transcript": transcript,
            "duration": call_data.get("duration"),
            "ended_at": message.get("endedAt") or call_data.get("endedAt"),
            "metadata": payload
        }

    @staticmethod
    def _status_from_ended_reason(ended_reason: str, parent_spoke: bool) -> str:
        """Map a Vapi endedReason to completed / busy / no-answer / failed."""
        if ended_reason == "customer-busy":
            return "busy"
        if ended_reason in ("customer-did-not-answer", "voicemail"):
            return "no-answer"
        failure = any(
            marker in ended_reason
            for marker in ("error", "failed-to-connect", "misdialed", "rejected")
        )
        # An error after the parent has spoken must not trigger a repeat call
        if failure and not parent_spoke:
            return "failed"
        return "completed"

    def _build_assistant_config(self, context: CallContext) -> Dict[str, Any]:
        """
        Build assistant configuration with student-specific context.

        Uses a reusable assistant structure with dynamic first message
        and system prompt that includes student information.
        """

        # If using a pre-created assistant, reference it and override message
        if self.assistant_id:
            return {
                "assistantId": self.assistant_id,
                "assistantOverrides": {
                    "firstMessage": self._get_first_message(context),
                    "variableValues": {
                        "studentName": context.student_name,
                        "absenceDate": context.absence_date
                    }
                }
            }

        # Otherwise, create inline assistant configuration
        # Vapi requires system prompt in model.messages, not as top-level systemPrompt
        return {
            "model": {
                "provider": "openai",
                "model": "gpt-5",
                "temperature": 0.7,
                "maxTokens": 500,
                "messages": [
                    {
                        "role": "system",
                        "content": self._get_system_prompt(context)
                    }
                ]
            },
            "voice": {
                "provider": "vapi",
                "voiceId": "Elliot"  # Vapi built-in male voice
            },
            "firstMessage": self._get_first_message(context),
            "endCallFunctionEnabled": True,
            "recordingEnabled": True,
            "maxDurationSeconds": settings.MAX_CALL_DURATION_SECONDS,
            "silenceTimeoutSeconds": 30,
            "responseDelaySeconds": 1
        }

    def _get_first_message(self, context: CallContext) -> str:
        """Generate the opening message for the call."""
        return (
            f"Hello, this is the attendance assistant calling from the college regarding "
            f"{context.student_name}'s absence on {context.absence_date}. "
            f"May I please speak with a parent or guardian?"
        )

    def _get_system_prompt(self, context: CallContext) -> str:
        """
        Generate system prompt for the AI assistant.

        This creates a safe, professional prompt for college attendance calls.
        """
        return f"""You are a professional college attendance assistant calling about {context.student_name}'s absence on {context.absence_date}.

Your role and guidelines:
1. IDENTIFY: You are calling from the college attendance office
2. VERIFY: Confirm you are speaking with a parent or guardian of {context.student_name}
3. INFORM: Explain that {context.student_name} was marked absent on {context.absence_date}
4. INQUIRE: Ask for the reason for the absence
5. CLARIFY: If medical or extended absence, ask about expected return date
6. CONFIRM: Repeat back the information to ensure accuracy
7. CLOSE: Thank them and end the call politely

Important guidelines:
- Be warm, professional, and respectful
- Keep the call brief (under 3 minutes)
- Do NOT provide medical advice or diagnose conditions
- Do NOT ask for sensitive medical details beyond general reason (e.g., "not feeling well" is sufficient)
- Do NOT request personal information beyond what's needed for attendance
- If parent is busy or upset, offer to call back at a better time
- If voicemail, leave a brief message with callback number
- If wrong number or cannot reach guardian, note it and end the call

Information to collect:
- Confirmation that parent was aware of the absence
- General reason (sick, family matter, personal, appointment, other)
- Expected duration (returning tomorrow, few days, this week, unknown)
- Whether follow-up is needed (callback requested, documentation needed)

Example conversation flow:
1. "Hello, this is the attendance assistant from the college..."
2. "Am I speaking with a parent or guardian of {context.student_name}?"
3. "We're calling because {context.student_name} was absent on {context.absence_date}. Were you aware of this absence?"
4. "Can you tell me the reason for the absence?"
5. "When do you expect {context.student_name} to return to classes?"
6. "Just to confirm, [repeat back the information]. Is that correct?"
7. "Thank you for the information. We hope {context.student_name} feels better soon. Have a good day."

End the call naturally when you have the needed information or if the parent requests it."""

    def _extract_transcript(self, call_data: Dict[str, Any]) -> Optional[str]:
        """Extract and format transcript from call data."""

        # Check for direct transcript field
        if call_data.get("transcript"):
            return call_data["transcript"]

        # Format from messages array
        messages = call_data.get("messages", [])
        if messages:
            return self._format_messages(messages)

        return None

    def _format_messages(self, messages: list) -> str:
        """Format message array into readable transcript."""

        transcript_lines = []
        for msg in messages:
            role = msg.get("role", "unknown")
            # Webhook turns use "message"; the system prompt is not speech
            content = msg.get("content") or msg.get("message", "")
            if role == "system":
                continue
            timestamp = msg.get("time", "")

            if content:
                if timestamp:
                    transcript_lines.append(f"[{timestamp}] {role.upper()}: {content}")
                else:
                    transcript_lines.append(f"{role.upper()}: {content}")

        return "\n".join(transcript_lines) if transcript_lines else None

    def _parse_datetime(self, dt_str: Optional[str]) -> Optional[datetime]:
        """Parse ISO datetime string."""
        if not dt_str:
            return None
        try:
            return datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
        except Exception:
            return None
