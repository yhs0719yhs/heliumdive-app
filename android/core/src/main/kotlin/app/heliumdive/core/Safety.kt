package app.heliumdive.core

/** What a step would really hit, as Android's accessibility tree describes it. */
data class Target(
    val name: String = "",
    val id: String = "", // the developer's name for it, such as send_button
    val app: String = "",
    val button: Boolean = false, // a real button, not only something that reacts to a tap
    val clickable: Boolean = false,
    val toggle: Boolean = false,
    val editable: Boolean = false,
    val password: Boolean = false,
    val dialog: String = "", // the text of the small window around it
    val own: Boolean = false,
    val known: Boolean = true,
)

/** A step that is never carried out. */
class Blocked(message: String) : Exception(message)

/**
 * Independent check of every step before it runs. The model marks risky steps itself. This does not
 * rely on that: it also looks at what is really under the finger or has the focus.
 */
object Safety {
    private val RISKY = Regex(
        "보내기|전송|발송|답장|게시|등록|제출|발행|공유|업로드|삭제|제거|지우기|비우기|초기화|포맷|탈퇴|해지|차단|" +
            "결제|구매|구입|주문|송금|이체|충전|구독|동의|수락|승인|허용|설치|덮어쓰기|바꾸기|로그아웃|전화 ?걸기|통화|" +
            "휴지통으로|신청|예약|저장 ?안 ?함|저장하지 않|don.t save|place (your )?order|move to (the )?(trash|bin)|" +
            "\\b(send|submit|post|publish|share|upload|reply|delete|remove|erase|discard|reset|format|uninstall|install|" +
            "pay|buy|purchase|checkout|order now|subscribe|transfer|agree|accept|allow|approve|confirm|authorize|" +
            "overwrite|replace|sign out|log ?out|empty|call|block)\\b",
        RegexOption.IGNORE_CASE,
    )
    private val HARMLESS = Regex("(동의|허용|수락) ?안 ?함|(동의|허용|수락)하지 않|이름 바꾸기|설치된|통화 ?(기록|목록)|\\brename\\b", RegexOption.IGNORE_CASE)
    private val RISKY_ID = Regex("(^|[_/])(btn_?)?(send|delete|remove|pay|buy|purchase|order|submit|post|publish|transfer|confirm|agree|allow|install|uninstall|call)(_|$|btn|button)", RegexOption.IGNORE_CASE)
    private val YES = Regex("^(확인|예|네|계속|ok|yes|continue)$", RegexOption.IGNORE_CASE)
    private val MESSENGERS = Regex(
        "kakao\\.talk|discord|telegram|\\.slack|teams|line\\.android|whatsapp|securesms|facebook\\.(orca|katana)|instagram|" +
            "twitter|messaging|samsung\\.android\\.email|android\\.gm$|outlook|nhn\\.android\\.mail|tencent\\.mm|snapchat|threads",
        RegexOption.IGNORE_CASE,
    )
    private val SETTINGS = Regex("\\.settings$|permissioncontroller|packageinstaller|samsung\\.accessibility", RegexOption.IGNORE_CASE)
    private val SEARCH = Regex("검색|받는 ?사람|수신|참조|search|recipient|^(to|cc)\\b", RegexOption.IGNORE_CASE)
    private val TERMINALS = Regex("termux|terminal|connectbot|juicessh", RegexOption.IGNORE_CASE)

    private fun risky(name: String) = RISKY.containsMatchIn(HARMLESS.replace(name, ""))

    private fun pressReason(target: Target): String? {
        val name = target.name.trim()
        // Long names are rows of a list or sentences. A long name of a real button is still a button.
        if ((name.length <= 60 || target.button) && risky(name)) return "'${name.take(40)}' 버튼을 누릅니다"
        if (RISKY_ID.containsMatchIn(target.id.substringAfter(":id/"))) return "'${name.ifEmpty { target.id.substringAfter(":id/") }.take(40)}' 버튼을 누릅니다"
        if (YES.matches(name) && risky(target.dialog)) return "'${target.dialog.take(60)}' 창에서 '$name'을 누릅니다"
        if (target.toggle && SETTINGS.containsMatchIn(target.app)) return "'${name.take(40)}' 설정을 바꿉니다"
        if (name.isEmpty() && target.clickable && !target.editable && MESSENGERS.containsMatchIn(target.app)) return "메신저에서 이름 없는 버튼을 누릅니다"
        return null
    }

    /** Why the user must confirm this step, or null. Throws [Blocked] when it is forbidden. */
    fun review(step: Step, target: Target): String? {
        if (target.own) throw Blocked("HeliumDive's own window may not be operated.")
        when (step.action) {
            "type" -> {
                if (target.password) throw Blocked("This is a password field. The user has to fill it in themselves.")
                if (!target.known || !target.editable) throw Blocked("No text field has the focus. Tap the field and retry.")
            }
            "tap", "long_press" -> {
                if (!target.known) return "무엇을 누르는지 확인할 수 없습니다"
                pressReason(target)?.let { return it }
            }
            "key" -> if (step.text == "enter") {
                if (TERMINALS.containsMatchIn(target.app)) return "터미널에서 명령을 실행합니다"
                if (MESSENGERS.containsMatchIn(target.app) && !SEARCH.containsMatchIn("${target.name} ${target.id.substringAfter(":id/")}")) return "메시지가 전송될 수 있습니다"
            }
        }
        val sendsLines = step.action == "type" && "\n" in step.text
        if (sendsLines && TERMINALS.containsMatchIn(target.app)) return "터미널에서 명령을 실행합니다"
        return if (step.risky) step.why.trim().take(80).ifEmpty { "되돌리기 어려운 동작입니다" } else null
    }
}
