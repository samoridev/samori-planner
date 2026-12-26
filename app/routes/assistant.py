"""The assistant chat, and voice to text for every page that has a microphone button."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import ai, assistant, prefs
from app.auth import require_api_login, require_page_login
from app.db import get_db
from app.models import AssistantMessage
from app.web import back, is_htmx, not_found, now_local, render

router = APIRouter()
EXAMPLES = [
    "فردا ساعت ده صبح دندان‌پزشکی دارم، یک ساعت قبلش یادم بینداز.",
    "پنجشنبه عصر با علی قهوه، ساعت پنج و نیم.",
    "فردا چه برنامه‌هایی دارم؟",
    "امروز بالاخره تمرین حلقه‌ها را تمام کردم و حس خوبی دارم. در دفترچه بنویس.",
]


@router.get("/app/assistant", dependencies=[Depends(require_page_login)])
def assistant_page(request: Request, db: Session = Depends(get_db)):
    p = prefs.get_all(db)
    return render(
        request,
        "assistant.html",
        {
            "tab": "assistant",
            "bubbles": [assistant.bubble(m) for m in assistant.history(db)],
            "ai_ready": ai.ready(p),
            "examples": EXAMPLES,
        },
    )


@router.post("/app/assistant", dependencies=[Depends(require_page_login)])
async def send_message(request: Request, text: str = Form(""), db: Session = Depends(get_db)):
    p = prefs.get_all(db)
    try:
        user_msg, reply = await run_in_threadpool(assistant.send, db, p, text, now_local())
    except ai.AIError as exc:
        if not is_htmx(request):
            return back("/app/assistant")
        return render(request, "partials/assistant_error.html", {"error": str(exc)})
    if not is_htmx(request):
        return back("/app/assistant")
    response = render(
        request,
        "partials/assistant_turn.html",
        {"bubbles": [assistant.bubble(user_msg), assistant.bubble(reply)]},
    )
    response.headers["HX-Trigger"] = "assistant-sent"
    return response


@router.post("/app/assistant/{msg_id}/undo/{index}", dependencies=[Depends(require_page_login)])
def undo_action(request: Request, msg_id: int, index: int, db: Session = Depends(get_db)):
    msg = db.get(AssistantMessage, msg_id)
    if msg is None or msg.role != "assistant":
        raise not_found()
    assistant.undo(db, msg, index)
    if not is_htmx(request):
        return back("/app/assistant")
    return render(request, "partials/assistant_bubble.html", {"b": assistant.bubble(msg)})


@router.post("/app/assistant/clear", dependencies=[Depends(require_page_login)])
def clear_chat(db: Session = Depends(get_db)):
    assistant.clear(db)
    return back("/app/assistant")


@router.post("/app/voice", dependencies=[Depends(require_api_login)])
async def voice(request: Request, db: Session = Depends(get_db)):
    """A recorded voice note in the body; answers {"text": ...} or {"error": ...}."""
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > ai.MAX_AUDIO_BYTES:
        return JSONResponse({"error": "صدا خیلی طولانی است. حداکثر چند دقیقه ضبط کن."}, status_code=413)
    audio = await request.body()
    p = prefs.get_all(db)
    try:
        text = await run_in_threadpool(
            ai.voice_to_text, db, p, audio, request.headers.get("content-type", "")
        )
    except ai.AIError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"text": text})
