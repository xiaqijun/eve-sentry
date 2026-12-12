"""Legacy QQ analysis queue payload."""

from datetime import datetime

from pydantic import BaseModel


class AnalysisRequest(BaseModel):
    request_id: str
    msg_id: str
    group_openid: str
    member_openid: str
    character_names: list[str]
    received_at: datetime
    fetch_deadline_at: datetime
    reply_deadline_at: datetime
    reply_seq: int = 1
    admission_batch_id: str | None = None
    proactive: bool = False
