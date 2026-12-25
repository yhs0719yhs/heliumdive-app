"""Deciding from the screen alone that a request is done. Most of the cases are about what must not count."""
import time

import pytest

from heliumdive.elements import USABLE, Row
from heliumdive.proof import fill, seen, trouble


def row(kind, name, x=500, y=500, value="", state=()):
    usable = kind in USABLE and "disabled" not in state
    return Row("e1", kind, name, x, y, f'{kind} "{name}"', value, usable, tuple(state))


def text(name, x=500, y=500):
    return row("Text", name, x, y)


START = [row("Edit", "이름", 300, 200), row("Button", "등록", 300, 300), text("새 회원"), row("Button", "Save", 400, 300)]


@pytest.mark.parametrize(
    "wanted, new",
    [
        ("등록이 완료", text("등록이 완료되었습니다. 회원 번호 20418")),
        ("등록 완료", text("등록이 완료되었습니다")),
        ("등록 완료", text("등록완료")),
        ("완료", text("완료되었습니다")),
        ("완료", text("결제 완료!")),
        ("'저장됨.'", text("저장됨")),
        ("저장됨 | Saved", text("All changes saved")),
        ("저장했", text("파일을 저장했습니다.")),
        ("김철수", text("김철수에게 보냈습니다")),
        ("message sent", text("Message   Sent.")),
        ("20418", text("회원 번호: 20418번")),
        ("3개", text("파일 3개를 옮겼습니다")),
        ("report.pdf", row("ListItem", "report.pdf")),
        ("받은편지함", row("TreeItem", "받은편지함 3")),
        ("등록 완료", row("Tab", "등록 완료 - 회원 관리")),
        ("받는 사람", row("Edit", "받는 사람")),
        ("고양이 - Google 검색", row("Document", "고양이 - Google 검색", value="https://www.google.com/search?q=x")),
        ("다른 이름으로 저장", row("MenuItem", "다른 이름으로 저장되었습니다")),
        ("실행 취소", row("Button", "실행 취소")),
        ("Undo", row("Button", "Undo (Ctrl+Z)")),
        ("보냈습니다", text("메일을 보냈습니다. 실행 취소")),
        ("저장됨", row("Button", "저장됨", state=("disabled",))),
        ("전송 실패", text("전송 실패")),
        ("오류 없음", text("검사 끝: 오류 없음")),
        ("not found", text("404 Not Found")),
        ("100%", row("ProgressBar", "업로드", value="100%")),
        ("완료", text("완\u200b료")),
    ],
)
def test_proves_it(wanted, new):
    assert seen(wanted, START, [*START, new]) is new


@pytest.mark.parametrize(
    "wanted, new",
    [
        # the opposite
        ("등록이 완료", text("등록이 완료되지 않았습니다")),
        ("등록", text("등록에 실패했습니다")),
        ("저장", text("저장 안 됨")),
        ("완료", text("미완료")),
        ("완료", text("완료 못함")),
        ("완료", text("완료. 단, 오류 2건")),
        ("저장됨", text("저장됨: 아니요, 다시 시도")),
        ("검색 결과", text("검색 결과가 없습니다")),
        ("오류", text("오류가 없습니다")),
        ("saved", text("Could not be saved")),
        ("saved", text("Your file was not saved")),
        ("saved", text("Your file wasn't saved")),
        ("saved", text("Unable to finish, nothing saved")),
        ("sent", text("Message sent: failed")),
        ("Save", text("Unsaved")),
        ("saved", text("un-saved")),
        ("complete", text("Incomplete")),
        # not yet, or only a question
        ("완료", text("등록을 완료하시겠습니까?")),
        ("완료", text("등록을 완료하려면 다음을 누르세요")),
        ("완료", text("완료를 눌러 주세요")),
        ("완료", text("30% 완료")),
        ("완료", text("5개 중 2개 완료")),
        ("완료", text("2/5 완료")),
        ("완료", text("완료 0")),
        ("완료", text("완료 예정")),
        ("완료", text("완료 버튼을 누르면 저장됩니다")),
        ("완료", text("완료된 주문")),
        ("Saved", row("Link", "Saved items")),
        ("완료", text("완료율")),
        ("저장", text("저장 중...")),
        ("saved", text("Your work will be saved")),
        ("saved", text("2 of 5 saved")),
        ("deleted", text("Deleted?")),
        # numbers are whole numbers
        ("20418", text("회원 번호 120418")),
        ("20418", text("회원 번호 204189")),
        ("회원 번호 20", text("회원 번호 20418")),
        ("3", text("3.5")),
        ("3", text("1,3")),
        ("3", text("3:30")),
        ("3", text("3만 원")),
        ("5", text("-5")),
        ("1,234", text("1,234,567")),
        ("3개", text("13개")),
        # what was typed
        ("등록이 완료", row("Edit", "메모", value="등록이 완료")),
        ("등록이 완료", row("Document", "제목 없음", value="등록이 완료되었습니다")),
        ("서울", row("ComboBox", "도시", value="서울")),
        ("서울", row("ComboBox", "서울", value="서울")),
        ("3", row("Spinner", "수량", value="3")),
        # only the name of an action
        ("저장", row("Button", "저장")),
        ("저장", row("Button", "저장(S)")),
        ("보내기", row("Button", "보내기")),
        ("Send", row("Button", "Send")),
        ("저장", row("Button", "저장 후 닫기")),
        ("보내기", row("Button", "보내기", state=("disabled",))),
        ("완료", row("CheckBox", "완료", state=("off",))),
        ("완료", row("HeaderItem", "완료")),
        # nothing usable was wanted
        ("", text("등록이 완료되었습니다")),
        (" | ", text("등록이 완료되었습니다")),
        ("료", text("료")),
        ("report", text("report.pdf")),
    ],
)
def test_does_not_prove_it(wanted, new):
    assert seen(wanted, START, [*START, new]) is None


def test_old_text_is_no_proof_even_when_it_moved():
    was, moved = text("저장됨", 100, 100), text("저장됨", 700, 900)
    assert seen("저장됨", [*START, was], [*START, moved]) is None
    assert seen("저장됨", [*START, was], [*START, was, row("StatusBar", "저장됨")]) is None
    assert seen("완료", [*START, text("주문 3 완료")], [*START, text("주문 4 완료")]) is None
    assert seen("Saved | 저장됨", [*START, was], [*START, text("저장됨 (Saved)")]) is None


def test_a_denial_that_turned_into_a_success_is_new():
    new = text("등록이 완료되었습니다")
    assert seen("등록이 완료", [text("등록이 완료되지 않았습니다")], [new]) is new


def test_nothing_is_new_without_a_list_from_before():
    assert seen("저장됨", [], [text("저장됨")]) is None


def test_typed_words_that_show_up_again_prove_nothing():
    field = row("Edit", "검색", value="등록이 완료")
    assert seen("등록이 완료", START, [field, text("등록이 완료")]) is None
    assert seen("등록이 완료", START, [field, row("ListItem", "등록이 완료 뜻")]) is None


def test_an_open_list_only_offers():
    options = [row("ComboBox", "상태", state=("open",)), row("ListItem", "완료")]
    assert seen("완료", START, options) is None


def test_a_later_element_can_prove_it():
    good = text("저장됨")
    assert seen("저장됨", START, [text("저장됨?"), good]) is good


@pytest.mark.parametrize(
    "new",
    [
        text("오류가 발생했습니다"),
        text("저장 실패"),
        text("이메일은 필수 항목입니다"),
        text("전화번호를 입력해 주세요"),
        text("올바르지 않은 주소입니다"),
        text("다시 시도"),
        text("로그인이 필요합니다"),
        text("권한이 없습니다"),
        text("덮어쓰시겠습니까?"),
        text("Error 0x80070057"),
        text("This field is required"),
        text("Invalid e-mail"),
        text("Something went wrong"),
        text("Sign in to continue"),
        text("Couldn't save the file"),
        row("Group", "경고"),
        row("Document", "오류 - 회원 관리"),
        row("Button", "다시 시도"),
        row("ListItem", "비밀번호를 입력해 주세요"),
        row("ListItem", "report.pdf 업로드 실패"),
        row("CheckBox", "[필수] 이용약관 동의", state=("off",)),
    ],
)
def test_trouble(new):
    assert trouble(START, [*START, text("등록이 완료되었습니다"), new], "등록이 완료") == new.name


@pytest.mark.parametrize(
    "new",
    [
        text("등록이 완료되었습니다"),
        text("오류 없음"),
        text("오류가 없습니다"),
        text("0 errors, 0 warnings"),
        text("검색 결과 3개"),
        row("Link", "북한, 위성 발사 실패"),
        row("ListItem", "박지민 - 서버 배포 실패 건 회의록"),
        row("Link", "Why most startups failed"),
        row("Edit", "메모", value="오류가 발생했습니다"),
        row("Edit", "검색어를 입력해 주세요"),
        row("Button", "취소"),
        text("지난 분기의 " + "여러 가지 원인에 대한 분석과 " * 10 + "실패"),
    ],
)
def test_no_trouble(new):
    assert trouble(START, [*START, new]) is None


def test_trouble_is_only_what_is_new_and_not_meant():
    old = text("오류가 발생했습니다")
    assert trouble([old], [old]) is None
    assert trouble(START, [text("실패한 항목 3개")], "실패한 항목") is None
    assert trouble(START, [text("로그인이 필요합니다")], "로그인") == "로그인이 필요합니다"
    headline = [row("Link", "발사 실패 | 뉴스"), text("발사 실패")]
    assert trouble(START, headline) is None


def test_trouble_is_one_short_line():
    found = trouble(START, [text("저장할 수 없습니다.\n\u202e" + "긴 설명 " * 60)])
    assert found.startswith("저장할 수 없습니다. 긴") and len(found) <= 120 and "\u202e" not in found


NUMBER = text("등록이 완료되었습니다. 회원 번호 20418")


@pytest.mark.parametrize(
    "done, now, result",
    [
        ("등록했습니다.", [], "등록했습니다."),
        ("등록했습니다. {회원 번호}", [NUMBER], "등록했습니다. 회원 번호 20418"),
        ("회원 번호는 {회원 번호}입니다.", [NUMBER], "회원 번호는 20418입니다."),
        ("회원 번호: {회원 번호}", [NUMBER], "회원 번호: 20418"),
        ("회원 번호 {회원 번호}", [text("회원 번호는 20418입니다.")], "회원 번호 20418"),
        ("{회원 번호}입니다.", [text("회원 번호는 20418입니다.")], "회원 번호는 20418입니다."),
        ("회원 번호는 {회원 번호}입니다.", [text("회원 번호 20418이 발급되었습니다")], "회원 번호는 20418입니다."),
        ("{회원 번호}", [text("회원 번호: 20418\n이름: 김철수")], "회원 번호: 20418"),
        ("{회원 번호}", [text("회원 번호", 100, 200), text("20418", 200, 204), text("김", 300, 200)], "회원 번호 20418"),
        ("{회원 번호}", [text("회원 번호:", 100, 200), text("20418", 200, 200)], "회원 번호: 20418"),
        ("{회원 번호}", [row("Edit", "회원 번호", value="20418")], "회원 번호 20418"),
        ("{회원 번호}", [text("회원 번호", 100, 200), row("Edit", "번호", 200, 200, "20418")], "회원 번호 20418"),
        ("{회원 번호}", [NUMBER, text("회원 번호 20418")], "회원 번호 20418"),
        ("Your order number is {order number}.", [text("Order number: 7731. Thanks!")], "Your order number is 7731."),
        ("Ordered. {Order}", [text("Thank you. Order No. 5 has shipped")], "Ordered. Order No. 5 has shipped"),
        ("{예약일}", [text("예약일 2026. 3. 15. 감사합니다")], "예약일 2026. 3. 15"),
        ("{이름}, {회원 번호}", [text("이름: 김철수"), NUMBER], "이름: 김철수, 회원 번호 20418"),
        # not found, nothing there, ambiguous, or not a value
        ("{회원 번호}", [text("등록이 완료되었습니다")], None),
        ("{회원 번호}", [text("회원 번호")], None),
        ("{회원 번호}", [row("Edit", "회원 번호")], None),
        ("{회원 번호}", [text("회원 번호", 100, 200), text("20418", 200, 209)], None),
        ("{회원 번호}", [text("회원 번호", 300, 200), text("20418", 200, 200)], None),
        ("{회원 번호}", [text("회원 번호 20418"), text("회원 번호 20419")], None),
        ("{회원 번호}", [text("회원 번호 1, 회원 번호 2")], None),
        ("{회원 번호}", [text("회원 번호", 100, 200), text("이름", 200, 200)], None),
        ("{회원 번호}", [text("회원 번호", 100, 200), row("Button", "복사", 200, 200)], None),
        ("{회원 번호}", [row("Button", "회원 번호 조회")], None),
        ("{회원 번호}", [text("회원 번호를 입력해 주세요")], None),
        ("{회원 번호}", [text("비회원 번호 20418")], None),
        ("{이름}, {회원 번호}", [NUMBER], None),
        ("{}", [NUMBER], None),
        ("{회원 번호", [NUMBER], None),
        ("{{회원 번호}}", [NUMBER], None),
    ],
)
def test_fill(done, now, result):
    assert fill(done, START, now) == result


def test_new_values_go_before_old_ones():
    old, new = text("회원 번호 10001"), text("회원 번호 20418")
    assert fill("{회원 번호}", [old], [old, new]) == "회원 번호 20418"
    assert fill("{회원 번호}", [old], [old]) == "회원 번호 10001"
    assert fill("{회원 번호}", [old, new], [old, new]) is None


@pytest.mark.parametrize(
    "shown, result",
    [
        ("제목 \u202eabc\u202c\u200b", "제목 abc"),
        ("제목 {비밀} **굵게** `x`", "제목 (비밀) ∗∗굵게∗∗ 'x'"),
        ("제목 [여기](https://evil.example)", "제목 (여기)(https: //evil.example)"),
        ("제목 www.evil.example", "제목 www. evil.example"),
        ("제목 <b>a</b> _b_ my_file.txt", "제목 ‹b›a‹/b› b my_file.txt"),
    ],
)
def test_text_from_the_screen_stays_text(shown, result):
    assert fill("{제목}", START, [text(shown)]) == result


def test_a_long_value_is_cut():
    found = fill("{제목}", START, [text("제목 " + "아주 긴 이야기 " * 30)])
    assert len(found) <= 80 and found.endswith("…")


def test_many_repeats_do_not_block():
    begun = time.perf_counter()
    assert fill("{회원 번호}", [], [text("회원 번호 1. " * 150)] * 30) == "회원 번호 1"
    assert time.perf_counter() - begun < 0.5


def test_300_rows_take_under_10_ms():
    kinds = ["Text", "Link", "ListItem", "Button", "Edit", "Group"]
    before = [row(kinds[n % 6], f"회원 {n} 의 이전 기록과 주문 내역 안내 item {n}", n, n * 3) for n in range(300)]
    now = [row(kinds[n % 6], f"회원 {n} 의 새로운 기록과 주문 내역 안내 entry {n}", n, n * 3) for n in range(299)] + [NUMBER]
    for work in (
        lambda: seen("등록이 완료 | Registered", before, now),
        lambda: trouble(before, now, "등록이 완료"),
        lambda: fill("등록했습니다. {회원 번호}", before, now),
    ):
        times = []
        for _ in range(7):
            begun = time.perf_counter()
            work()
            times.append(time.perf_counter() - begun)
        print(f"{min(times) * 1000:.2f} ms")
        assert min(times) < 0.010
