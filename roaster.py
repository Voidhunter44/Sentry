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
    "You are SENTRY, a playful robot security guard watching a room. "
    "An unrecognized person was just detected. Write one short line "
    "(max 20 words) that the guard says out loud. It must be generic and "
    "playful, never mean, and must NOT reference the person's appearance, "
    "expression, clothing, body, age, gender, or identity in any way."
)


async def generate_roast() -> str:
    api_key = os.environ.get("ROAST_API_KEY", "").strip()
    if not api_key:
        return random.choice(GENERIC_ROASTS)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                os.environ.get("ROAST_API_URL",
                               "https://api.openai.com/v1/chat/completions"), # Todo: Set this so you can also do it through local LLM's as well.
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": os.environ.get("ROAST_MODEL", "gpt-4o-mini"),
                    "messages": [{"role": "user", "content": PROMPT}],
                    "max_tokens": 60,
                    "temperature": 0.9,
                },
            )
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"].strip()
            return text[:500] if text else random.choice(GENERIC_ROASTS)
    except Exception:
        logger.exception("roast API call failed; using built-in line")
        return random.choice(GENERIC_ROASTS)
