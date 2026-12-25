"""Telugu call configuration and English dashboard fields."""
from datetime import datetime

from app.schemas import AbsenceReportResponse
from app.models import AbsenceReport
from app.models.enums import AbsenceCategory
from app.services.vapi_provider import VapiProvider
from app.services.voice_provider import CallContext


def context():
    fields = {name: "x" for name in CallContext.__annotations__}
    fields.update(student_name="Ravi", absence_date="2026-12-24")
    return CallContext(**fields)


def test_both_call_paths_use_telugu_speech_settings():
    provider = VapiProvider()
    for assistant_id, key in [(None, None), ("asst", "assistantOverrides")]:
        provider.assistant_id = assistant_id
        config = provider._build_assistant_config(context())
        config = config[key] if key else config
        assert config["transcriber"]["languages"] == ["te", "en"]
        assert config["voice"]["voiceId"] == "te-IN-ShrutiNeural"
        assert config["firstMessage"].startswith("నమస్కారం")


def test_report_exposes_english_and_keeps_original_transcript():
    now = datetime.utcnow()
    report = AbsenceReport(
        id="1", call_id="2", student_id="3", attendance_id="4", reason="Fever",
        category=AbsenceCategory.UNKNOWN, confidence_score=0.9, parent_confirmed=True,
        follow_up_required=False, transcript="User: మా అబ్బాయికి fever వచ్చింది",
        raw_extraction={"english_response": "My son has a fever."}, created_at=now, updated_at=now)
    data = AbsenceReportResponse.model_validate(report)
    assert data.english_response == "My son has a fever."
    assert "fever వచ్చింది" in data.transcript
