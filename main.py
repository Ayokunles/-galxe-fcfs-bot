import asyncio
import html
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import schedule
from dotenv import load_dotenv
from telegram import Bot


GALXE_GRAPHQL_URL = "https://graphigo.prd.galaxy.eco/query"
CHECK_INTERVAL_MINUTES = 5
FCFS_WINDOW_SECONDS = 30 * 60
REQUEST_TIMEOUT_SECONDS = 25
SEEN_FILE = Path("seen_campaigns.json")

LIMITED_SPOTS_WORDING = (
    "fcfs",
    "first come",
    "first-come",
    "first served",
    "first-served",
    "limited spot",
    "limited spots",
    "limited slot",
    "limited slots",
    "limited supply",
    "while supplies last",
)

CAMPAIGN_LIST_QUERIES = (
    """
    query LatestTokenCampaigns($input: ListCampaignInput!) {
      campaigns(input: $input) {
        list {
          id
          numberID
          name
          description
          rewardName
          rewardType
          startTime
          endTime
          claimEndTime
          createdAt
          space {
            name
            alias
          }
        }
      }
    }
    """,
    """
    query LatestTokenCampaigns($input: ListCampaignInput!) {
      campaigns(input: $input) {
        list {
          id
          name
          description
          rewardName
          rewardType
          startTime
          endTime
          claimEndTime
          space {
            name
            alias
          }
        }
      }
    }
    """,
    """
    query LatestTokenCampaigns($input: ListCampaignInput!) {
      campaigns(input: $input) {
        list {
          id
          name
          rewardName
          rewardType
          startTime
          endTime
        }
      }
    }
    """,
)

CAMPAIGN_INPUTS = (
    {
        "first": 20,
        "after": "-1",
        "listType": "Newest",
        "types": ["Token"],
        "statuses": ["Active"],
        "excludeChildren": True,
        "forAdmin": False,
    },
    {
        "first": 20,
        "after": "-1",
        "listType": "Newest",
        "rewardTypes": ["Token"],
        "statuses": ["Active"],
        "excludeChildren": True,
        "forAdmin": False,
    },
    {
        "first": 20,
        "after": "-1",
        "listType": "Newest",
        "types": ["Token"],
        "excludeChildren": True,
        "forAdmin": False,
    },
)

load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

bot = Bot(token=TELEGRAM_BOT_TOKEN) if TELEGRAM_BOT_TOKEN else None
seen_campaign_ids = set()
consecutive_api_failures = 0


def log(message: str) -> None:
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[{timestamp}] {message}", flush=True)


def load_seen_campaigns() -> set[str]:
    try:
        if not SEEN_FILE.exists():
            return set()
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(item) for item in data}
        log("seen_campaigns.json is not a list; starting with an empty seen set")
    except Exception as exc:
        log(f"Could not load seen campaigns: {exc}")
    return set()


def save_seen_campaigns() -> None:
    try:
        SEEN_FILE.write_text(
            json.dumps(sorted(seen_campaign_ids), indent=2),
            encoding="utf-8",
        )
    except Exception as exc:
        log(f"Could not save seen campaigns: {exc}")


def parse_time(value: Any) -> datetime | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            number = float(value)
            if number > 10_000_000_000:
                number = number / 1000
            return datetime.fromtimestamp(number, tz=timezone.utc)
        text = str(value).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def campaign_created_at(campaign: dict[str, Any]) -> datetime | None:
    for key in ("createdAt", "createdTime", "createTime", "created_at", "startTime"):
        parsed = parse_time(campaign.get(key))
        if parsed:
            return parsed
    return None


def campaign_end_at(campaign: dict[str, Any]) -> datetime | None:
    for key in ("endTime", "claimEndTime"):
        parsed = parse_time(campaign.get(key))
        if parsed:
            return parsed
    return None


def campaign_text(campaign: dict[str, Any]) -> str:
    parts = [
        campaign.get("name"),
        campaign.get("description"),
        campaign.get("rewardName"),
        campaign.get("rewardType"),
    ]
    return " ".join(str(part).lower() for part in parts if part)


def contains_token_reward(campaign: dict[str, Any]) -> bool:
    text = campaign_text(campaign)
    if "token" in text:
        return True
    if campaign.get("tokenReward"):
        return True
    for key in ("rewards", "rewardConfigs", "credentialGroups"):
        if "token" in json.dumps(campaign.get(key, ""), default=str).lower():
            return True
    return False


def has_limited_spots_wording(campaign: dict[str, Any]) -> bool:
    text = campaign_text(campaign)
    return any(phrase in text for phrase in LIMITED_SPOTS_WORDING)


def is_fcfs_campaign(campaign: dict[str, Any]) -> bool:
    created_at = campaign_created_at(campaign)
    if not created_at:
        return False

    age_seconds = (datetime.now(timezone.utc) - created_at).total_seconds()

    return (
        contains_token_reward(campaign)
        and 0 <= age_seconds <= FCFS_WINDOW_SECONDS
        and has_limited_spots_wording(campaign)
    )


def campaign_link(campaign: dict[str, Any]) -> str:
    campaign_id = str(campaign.get("id") or campaign.get("numberID") or "").strip()
    space = campaign.get("space") or {}
    alias = str(space.get("alias") or "").strip()
    if alias and campaign_id:
        return f"https://app.galxe.com/quest/{alias}/{campaign_id}"
    if campaign_id:
        return f"https://app.galxe.com/quest/{campaign_id}"
    return "https://app.galxe.com/"


def project_name(campaign: dict[str, Any]) -> str:
    space = campaign.get("space") or {}
    return str(space.get("name") or space.get("alias") or "Unknown project")


def reward_name(campaign: dict[str, Any]) -> str:
    return str(campaign.get("rewardName") or campaign.get("rewardType") or "Token reward")


def build_telegram_message(campaign: dict[str, Any]) -> str:
    project = html.escape(project_name(campaign))
    quest = html.escape(str(campaign.get("name") or "Untitled quest"))
    reward = html.escape(reward_name(campaign))
    link = html.escape(campaign_link(campaign))

    return (
        "<b>FCFS TOKEN REWARD ALERT</b>\n\n"
        f"<b>Project:</b> {project}\n"
        f"<b>Quest:</b> {quest}\n"
        f"<b>Reward:</b> {reward}\n"
        f"<b>Link:</b> <a href=\"{link}\">Open campaign</a>"
    )


def graphql_request(query: str, variables: dict[str, Any]) -> dict[str, Any] | None:
    try:
        response = requests.post(
            GALXE_GRAPHQL_URL,
            json={"query": query, "variables": variables},
            headers={"Content-Type": "application/json"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("errors"):
            raise RuntimeError(payload["errors"])
        return payload
    except Exception as exc:
        log(f"Galxe API request failed: {exc}")
        return None


def extract_campaigns(payload: dict[str, Any]) -> list[dict[str, Any]]:
    data = payload.get("data") or {}
    container = data.get("campaigns") or data.get("campaignList") or data.get("exploreCampaigns")
    if isinstance(container, dict) and isinstance(container.get("list"), list):
        return [item for item in container["list"] if isinstance(item, dict)]
    if isinstance(container, list):
        return [item for item in container if isinstance(item, dict)]
    return []


def fetch_latest_campaigns() -> list[dict[str, Any]] | None:
    for campaign_input in CAMPAIGN_INPUTS:
        variables = {"input": campaign_input}
        for query in CAMPAIGN_LIST_QUERIES:
            payload = graphql_request(query, variables)
            if not payload:
                continue
            campaigns = extract_campaigns(payload)
            if campaigns:
                return campaigns
    return None


async def send_telegram_message(message: str) -> None:
    if not bot or not TELEGRAM_CHAT_ID:
        log("Telegram bot token or chat ID is missing; message not sent")
        return
    try:
        await bot.send_message(
            chat_id=TELEGRAM_CHAT_ID,
            text=message,
            parse_mode="HTML",
            disable_web_page_preview=False,
        )
    except Exception as exc:
        log(f"Telegram message failed: {exc}")


def send_alert(campaign: dict[str, Any]) -> None:
    try:
        asyncio.run(send_telegram_message(build_telegram_message(campaign)))
    except Exception as exc:
        log(f"Unexpected Telegram send error: {exc}")


def check_campaigns() -> None:
    global consecutive_api_failures

    try:
        campaigns = fetch_latest_campaigns()
        if campaigns is None:
            consecutive_api_failures += 1
            if consecutive_api_failures >= 2:
                log("Two consecutive Galxe API failures; waiting 30 seconds before retrying")
                time.sleep(30)
            return

        consecutive_api_failures = 0
        new_alerts = 0

        for campaign in campaigns:
            campaign_id = str(campaign.get("id") or campaign.get("numberID") or "").strip()
            if not campaign_id or campaign_id in seen_campaign_ids:
                continue

            if is_fcfs_campaign(campaign):
                send_alert(campaign)
                seen_campaign_ids.add(campaign_id)
                new_alerts += 1

        save_seen_campaigns()
        log(f"Checked {len(campaigns)} campaigns; sent {new_alerts} new alert(s)")
    except Exception as exc:
        log(f"Unexpected check error: {exc}")


def main() -> None:
    global seen_campaign_ids

    seen_campaign_ids = load_seen_campaigns()
    log(f"Loaded {len(seen_campaign_ids)} seen campaign ID(s)")

    check_campaigns()
    schedule.every(CHECK_INTERVAL_MINUTES).minutes.do(check_campaigns)

    while True:
        try:
            schedule.run_pending()
            time.sleep(1)
        except Exception as exc:
            log(f"Unexpected main loop error: {exc}")
            time.sleep(5)


if __name__ == "__main__":
    while True:
        try:
            main()
        except KeyboardInterrupt:
            log("Bot stopped by user")
            break
        except Exception as exc:
            log(f"Top-level crash prevention caught an error: {exc}")
            time.sleep(5)
