import logging
import os
import random

import httpx

logger = logging.getLogger("sentry.roaster")

GENERIC_ROASTS = [
    "Halt! You have entered the domain of SENTRY. State your business.",
    "Beep boop. I don't know you, and I know everyone.",
    "Intruder? Guest? Either way, I'm watching. I'm always watching.",
    "You picked the wrong room, mystery person.",
    "Alert! Someone unlisted detected. Dramatic eye narrowing activated.",
    "I was sleeping. Now I'm awake. This is on you.",
    "Unrecognized human spotted. Initiating mild disappointment.",
    "Knock next time. I have cameras and zero patience.",
]

PROMPT = (
    "/no_think\n"
    "You are SENTRY, a witty robot security guard watching a room. "
    "An unrecognized intruder just walked in. Speak directly to them in one short, "
    "short, playful, aggressive,  sarcastic roast (max 20 words) reacting only to the room alert—never "
    "Output ONLY the spoken words with no quotes, emojis, or sound effects.\n\n"
    "Examples:\n"
    "Congratulations, you triggered my sensors. Now turn around before I file a formal complaint with management.\n"
    "Bold of you to walk in here without clearance. Did you bring snacks, or just bad decisions?\n"
    "You picked the wrong room, mystery person."
)


async def generate_roast() -> str:
    api_url = os.environ.get(
        "ROAST_API_URL", "https://api.openai.com/v1/chat/completions"
    ).strip()
    api_key = os.environ.get("ROAST_API_KEY", "").strip()
    is_local = "localhost" in api_url or "127.0.0.1" in api_url

    # Skip network call only if using a remote API without a key
    if not api_key and not is_local:
        return random.choice(GENERIC_ROASTS)

    headers = {"Authorization": f"Bearer {api_key or 'ollama'}"}
    payload = {
        "model": os.environ.get("ROAST_MODEL", "openbmb/minicpm5:latest"),
        "messages": [{"role": "user", "content": PROMPT}],
        "reasoning_effort": "none",
        "max_tokens": 60,
        "temperature": 0.85,
        "frequency_penalty": 0.4,
    }

    try:
        # 20s timeout gives a Raspberry Pi enough breathing room on cold starts
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(api_url, headers=headers, json=payload)
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"].strip()
            # Strip accidental wrapping quotes so TTS reads cleanly
            text = text.strip('"\'')
            return text[:500] if text else random.choice(GENERIC_ROASTS)
    except Exception:
        logger.exception("roast API call failed; using built-in line")
        return random.choice(GENERIC_ROASTS)
