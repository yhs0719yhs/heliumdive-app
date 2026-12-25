"""Where things are in the programs that are asked about most, so that the model can plan the whole way at once.

The names are those of the official Korean help pages (support.google.com, support.microsoft.com, read in December
2026). A program may write some differently: then the app does not find the name and shows the model the screen.
"""
from __future__ import annotations

import re

from .safety import BROWSERS

SITES = (  # the kind of page, by the title of the browser window
    ("Google Sheets", re.compile(r" - Google (Sheets|스프레드시트)\b", re.I)),
    ("Google Slides", re.compile(r" - Google (Slides|프레젠테이션)\b", re.I)),
    ("Google Docs", re.compile(r" - Google (Docs|문서)\b", re.I)),
    ("PowerPoint 웹", re.compile(r"Microsoft PowerPoint|PowerPoint (Online|for the web|웹)|\.pptx?\b(?!.* - Google)", re.I)),
    ("Excel 웹", re.compile(r"Microsoft Excel|Excel (Online|for the web|웹)|\.xlsx?\b(?!.* - Google)", re.I)),
)
PROGRAMS = {"excel.exe": "Excel", "powerpnt.exe": "PowerPoint"}

GOOGLE = """\
Any command by its name, without a position: "key alt+/", "type NAME", "key down", "key enter". Menus: 파일, 수정, 보기, 삽입, 서식, 도구."""
OFFICE = """\
Any command by its name, without a position: "key alt+q", "type NAME", "key down", "key enter"."""

MAPS = {
    "Google Sheets": GOOGLE + """ Also 데이터.
- Go to or select cells: "key ctrl+j", "type B2:F6", "key enter". Values: write_cells.
- Dropdown: select the cells, 삽입 > 드롭다운. Panel "데이터 확인 규칙": fill the values, 다른 항목 추가 for more, 완료. Remove: 규칙 삭제.
- Chart: select the data, 삽입 > 차트. Edit: double-click the chart. Panel "차트 편집기", tabs 설정 (차트 유형, 데이터 범위) and
  맞춤설정 (차트 및 축 제목 > 제목 텍스트; 계열 > 데이터 라벨; 원형 차트 > 조각 라벨 | 슬라이스 라벨; 범례). Move it by dragging.
- 서식 > 조건부 서식: panel, 다음 경우 셀 서식 지정, 완료. 서식 > 셀 병합. 보기 > 고정.
- 데이터 > 필터 만들기. 데이터 > 범위 정렬 > 고급 범위 정렬 옵션 > 정렬.
- Numbers: ctrl+shift+1 decimal, 3 date, 4 currency, 5 percent.
- 삽입 > 행 > 위에 행 1개 삽입 | 아래에 행 1개 삽입; 삽입 > 열 > 왼쪽에 열 1개 삽입 | 오른쪽에 열 1개 삽입. New tab: shift+f11.""",
    "Google Slides": GOOGLE + """ Also 슬라이드, 정렬.
- New slide: ctrl+m, as often as needed in one call. Next or previous: pagedown, pageup.
- Fields of a slide: esc, then tab goes from one to the next, enter begins to write, esc ends it.
- 슬라이드 > 레이아웃 적용. 슬라이드 > 테마 변경: panel on the right.
- 슬라이드 > 배경 변경: 색상 or 이미지, then 완료 (this slide) or 테마에 추가 (all).
- 삽입 > 텍스트 상자 | 도형 | 선; 삽입 > 이미지 > 컴퓨터에서 업로드 | 스톡 및 웹 | URL 사용; 삽입 > 오디오 (files in Drive only).
- 슬라이드 > 전환, and for a selected object 삽입 > 애니메이션: panel on the right (보기 > 모션), 애니메이션 추가.
- Size and place of an object: 서식 > 서식 옵션 > 크기 및 위치.""",
    "Google Docs": GOOGLE + """
- Headings: ctrl+alt+1 to 6, plain text ctrl+alt+0. Page break: ctrl+enter. Find and replace: ctrl+h (찾기, 바꾸기, 모두 바꾸기).
- 삽입 > 표 | 이미지; 삽입 > 페이지 요소 > 목차. 서식 > 단락 스타일. 파일 > 다운로드.""",
    "PowerPoint 웹": OFFICE + """ Tabs: 홈, 삽입, 디자인, 전환, 애니메이션, 보기.
- New slide: ctrl+m, as often as needed in one call. With a layout: 홈 > 새 슬라이드. Delete: thumbnail, delete. 홈 > 레이아웃.
- Fields of a slide: tab goes to the next one, enter begins to write, f2 ends it.
- 디자인: a theme, or 배경 > 단색 채우기 | 그림 삽입; for all slides 배경 > 모두 적용.
- 삽입 > 텍스트 상자; 삽입 > 도형 | 셰이프 (lands in the middle, no dragging); 삽입 > 그림 > 이 장치 | 스톡 이미지; 삽입 > 오디오.
- 전환: click one, then 모두 적용 for all slides. 애니메이션: select the object, click one; 시작, 지속 시간; 애니메이션 창.
- Notes: 보기 > 노트.""",
    "Excel 웹": OFFICE + """ Tabs: 홈, 삽입, 수식, 데이터, 보기.
- Go to cells: "key ctrl+g", "type B14", "key enter". Many values at once: type them with tabs and line breaks.
- Dropdown: 데이터 > 데이터 유효성 검사; 허용 = 목록, 원본 = O,X, 확인.
- Chart: select the data, alt+f1, or 삽입 > a type. Format: double-click it, panel 서식 | 데이터.
- 데이터 > 오름차순 정렬 | 내림차순 정렬 | 사용자 지정 정렬. Filter: ctrl+shift+l. 보기 > 틀 고정. Table: ctrl+l. New sheet: shift+f11.""",
    "PowerPoint": OFFICE + """ Tabs: 홈, 삽입, 디자인, 전환, 애니메이션, 보기.
- New slide: ctrl+m, as often as needed in one call. Duplicate: ctrl+shift+d. 홈 > 레이아웃.
- 디자인 > 배경 서식: pane with 단색 채우기, 그라데이션 채우기, 그림 또는 질감 채우기 | 그림 또는 텍스처 채우기, 모두 적용.
- 삽입 > 텍스트 상자 | 도형 (then drag); 삽입 > 그림 > 이 디바이스 | 이 장치; 삽입 > 오디오 > 내 PC의 오디오.
- 전환: click one, then 모두 적용 for all. 애니메이션: select the object, click one; 시작, 재생 시간 | 지속 시간; 애니메이션 창.""",
    "Excel": OFFICE + """ Tabs: 홈, 삽입, 수식, 데이터, 보기.
- Go to cells: "key f5", "type B14", "key enter". Many values at once: type them with tabs and line breaks.
- Dropdown: 데이터 > 데이터 유효성 검사; 제한 대상 | 허용 = 목록, 원본 = O,X, 확인.
- Chart: select the data, alt+f1, or 삽입 > 추천 차트 > 확인. 데이터 > 정렬. Filter: ctrl+shift+l. 보기 > 틀 고정. New sheet: shift+f11.""",
}


def app_name(process: str, title: str) -> str:
    """The program, or the kind of page in a browser. "" for any other page: which one it is concerns nobody."""
    process = process.lower()
    if process in BROWSERS:
        return next((name for name, pattern in SITES if pattern.search(title)), "")
    return PROGRAMS.get(process, process)


def map_for(app: str) -> str:
    return f"{app}, its usual names. Use them in `then` (NAME > NAME: click one after the other).\n{MAPS[app]}" if app in MAPS else ""
