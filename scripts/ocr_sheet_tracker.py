"""
주어진 화면 영역을 주기적으로 캡처해 OCR 결과를 구글 스프레드시트에
기록하는 간단한 유틸리티 스크립트입니다.

필수 의존성:
  pip install pyautogui pillow pytesseract gspread google-auth

시스템 요구 사항:
  - OS에 Tesseract OCR 바이너리가 설치되어 있어야 합니다.
  - X11/Wayland 등 GUI 세션 권한이 있어야 합니다.

사용 예시:
  python scripts/ocr_sheet_tracker.py \
    --service-account /path/cred.json \
    --sheet-name MySheet \
    --worksheet RawText \
    --region 100 200 640 200 \
    --interval 3
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Tuple

import pyautogui
import pytesseract
from google.oauth2.service_account import Credentials
import gspread


DEFAULT_SCOPES = ("https://www.googleapis.com/auth/spreadsheets",)


@dataclass
class TrackerConfig:
    service_account_path: Path
    sheet_name: str
    worksheet_name: str
    region: Tuple[int, int, int, int]  # (left, top, width, height)
    interval_sec: float
    lang: str
    dedupe: bool


def parse_args() -> TrackerConfig:
    parser = argparse.ArgumentParser(
        description="화면 영역 OCR -> Google Sheet 기록"
    )
    parser.add_argument(
        "--service-account",
        default=os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON"),
        type=Path,
        help="Google 서비스 계정 키(JSON) 경로",
    )
    parser.add_argument(
        "--sheet-name",
        default=os.environ.get("GOOGLE_SHEET_NAME"),
        required=False,
        help="대상 구글 스프레드시트 이름",
    )
    parser.add_argument(
        "--worksheet",
        default=os.environ.get("GOOGLE_WORKSHEET_NAME", "Sheet1"),
        help="워크시트 이름 (기본: Sheet1)",
    )
    parser.add_argument(
        "--region",
        nargs=4,
        type=int,
        metavar=("LEFT", "TOP", "WIDTH", "HEIGHT"),
        help="캡처할 화면 영역. 단위: 픽셀",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=float(os.environ.get("TRACK_INTERVAL_SECONDS", 5)),
        help="캡처 주기(초)",
    )
    parser.add_argument(
        "--lang",
        type=str,
        default=os.environ.get("TESSERACT_LANG", "eng"),
        help="Tesseract 언어 코드(eng, kor 등)",
    )
    parser.add_argument(
        "--dedupe",
        action="store_true",
        help="이전 값과 동일하면 시트에 기록하지 않음",
    )

    parsed = parser.parse_args()

    if not parsed.service_account:
        parser.error("--service-account 경로를 지정하거나 환경변수를 설정하세요.")

    if not parsed.sheet_name:
        parser.error("--sheet-name 값을 지정하거나 GOOGLE_SHEET_NAME 환경변수를 설정하세요.")

    if not parsed.region:
        parser.error("--region LEFT TOP WIDTH HEIGHT 형식으로 지정하세요.")

    return TrackerConfig(
        service_account_path=parsed.service_account.expanduser().resolve(),
        sheet_name=parsed.sheet_name,
        worksheet_name=parsed.worksheet,
        region=tuple(parsed.region),
        interval_sec=parsed.interval,
        lang=parsed.lang,
        dedupe=parsed.dedupe,
    )


def build_sheet_client(service_account_path: Path) -> gspread.Client:
    credentials = Credentials.from_service_account_file(
        str(service_account_path), scopes=DEFAULT_SCOPES
    )
    return gspread.authorize(credentials)


def ensure_worksheet(
    client: gspread.Client, sheet_name: str, worksheet_name: str
) -> gspread.Worksheet:
    spreadsheet = client.open(sheet_name)
    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=100, cols=4)
        worksheet.append_row(["timestamp", "text"])
    return worksheet


def capture_region(region: Tuple[int, int, int, int]):
    left, top, width, height = region
    logging.debug("Capturing region left=%s top=%s width=%s height=%s", *region)
    return pyautogui.screenshot(region=(left, top, width, height))


def run_ocr(image, lang: str) -> str:
    text = pytesseract.image_to_string(image, lang=lang)
    return text.strip()


def append_text_row(worksheet: gspread.Worksheet, text: str):
    worksheet.append_row(
        [datetime.utcnow().isoformat(timespec="seconds"), text],
        value_input_option="RAW",
    )


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    config = parse_args()

    if not config.service_account_path.exists():
        logging.error("서비스 계정 파일을 찾을 수 없습니다: %s", config.service_account_path)
        sys.exit(1)

    client = build_sheet_client(config.service_account_path)
    worksheet = ensure_worksheet(client, config.sheet_name, config.worksheet_name)
    logging.info(
        "Tracking region=%s interval=%ss sheet=%s/%s",
        config.region,
        config.interval_sec,
        config.sheet_name,
        config.worksheet_name,
    )

    last_text = None
    while True:
        try:
            image = capture_region(config.region)
            text = run_ocr(image, config.lang)
            if not text:
                logging.debug("OCR 결과 없음, 건너뜀")
            elif config.dedupe and text == last_text:
                logging.debug("이전값과 동일하여 기록하지 않음")
            else:
                append_text_row(worksheet, text)
                last_text = text
                logging.info("새 텍스트 기록: %s", text.replace("\n", " ")[:60])
        except KeyboardInterrupt:
            logging.info("사용자 중단, 종료합니다.")
            break
        except Exception as exc:
            logging.exception("처리 중 오류 발생: %s", exc)

        time.sleep(config.interval_sec)


if __name__ == "__main__":
    main()
