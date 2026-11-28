# 제작: 김은찬 · AI 세무실무 강의 실습 · 2026-11-21
# 개인 실습용 도구 — 재배포 금지
# ---------------------------------------------------------------
# law-axtax MCP 서버 (표준 라이브러리만 사용)
#
# stdout 은 Claude 와 주고받는 JSON-RPC 전용 채널이다.
# print() 한 줄이 섞이면 연결이 끊어진다. 로그는 전부 stderr 로.
# ---------------------------------------------------------------
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# 한글 Windows 필수: UTF-8 고정, 안 하면 한글이 깨져 연결이 끊긴다.
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8", newline="\n")
sys.stderr.reconfigure(encoding="utf-8")


def log(*args):
    """로그는 항상 stderr 로. (stdout 은 프로토콜 데이터 전용)"""
    print(*args, file=sys.stderr, flush=True)


def tool_result(text, is_error=False):
    """모든 도구가 돌려주는 단 하나의 모양. 성공/실패 모두 isError 만 다르다."""
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


# -- 법제처 API 공통 ------------------------------------------------
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.law.go.kr/"}


def read_key():
    """키는 코드에 적지 않는다. 환경변수 먼저, 그다음 로컬 파일."""
    oc = (os.environ.get("LAW_OC") or "").strip()
    if oc:
        return oc
    try:
        with open(r"C:\krlaw\law_oc.txt", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def http_get(url, params, timeout=25):
    full = url + "?" + urllib.parse.urlencode(params, encoding="utf-8")
    req = urllib.request.Request(full, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


NO_KEY = "[인증키 없음] setup_key.py 로 인증키를 먼저 저장하세요."


def is_refusal(raw):
    """'미신청된' 안내문 — 단어 하나로 판단하지 않고 세 신호를 함께 본다.
    (법령 본문에도 '미신청'이 들어 있어서)"""
    return (len(raw) < 8000
            and not raw.lstrip().startswith(("{", "["))
            and "미신청된" in raw)


# -- 법령 검색 --------------------------------------------------------
def search_law(keyword):
    """법령 검색 -> 사람이 읽는 목록(str). 링크 필드는 키가 섞일 수 있어 쓰지 않는다."""
    oc = read_key()
    if not oc:
        return NO_KEY
    raw = http_get("https://www.law.go.kr/DRF/lawSearch.do", {
        "OC": oc, "target": "law", "type": "XML",
        "query": keyword, "display": "100",   # 넓게 받아야 정확히 일치하는 법령이 안에 들어온다
    })
    root = ET.fromstring(raw)
    items = []
    for child in list(root):              # 자식이 있는 자식 = 결과 한 줄
        if not list(child):
            continue
        d = {}
        for f in list(child):
            if f.text and f.text.strip():
                d[f.tag] = f.text.strip()
        if d:
            items.append(d)
    if not items:
        return ("[검색결과 없음] '%s' — 키워드를 줄여서 다시 검색하세요"
                "(공백은 AND 조건)." % keyword)

    exact = [d for d in items if d.get("법령명한글", "") == keyword]   # 이름이 정확히 같은 것을 위로
    rest = [d for d in items if d not in exact]
    ordered = exact + rest

    lines = []
    for d in ordered[:15]:
        name = d.get("법령명한글", "?")
        lid = d.get("법령ID", "?")        # 조문 조회에 필요한 것
        stat = d.get("현행연혁코드", "")
        ef = d.get("시행일자", "")
        mark = "" if stat == "현행" else "  ⚠️ %s — 현행 아님(과거·예정 버전)" % (stat or "상태불명")
        lines.append("%s [법령ID %s] 시행 %s%s" % (name, lid, ef, mark))
    if len(ordered) > 15:
        lines.append("… 외 %d건 — 키워드를 더 좁혀 보세요." % (len(ordered) - 15))
    return "\n".join(lines)


# -- 조문 조회 --------------------------------------------------------
def jo_code(jo):
    """'제38조' / '제10조의2' / '38' -> 6자리 코드."""
    jo = str(jo).strip()
    if re.fullmatch(r"\d{6}", jo):
        return jo
    m = re.search(r"제?\s*(\d+)\s*조(?:\s*의\s*(\d+))?", jo)
    if m:
        return "%04d%02d" % (int(m.group(1)), int(m.group(2) or 0))
    return "%04d00" % int(jo) if jo.isdigit() else jo


def text_of(v):
    """조문내용/항내용/호내용은 문자열이 아닐 수 있다(리스트·딕셔너리). 어떤 모양이든 글만 꺼낸다."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    if isinstance(v, list):
        return "\n".join(t for t in (text_of(x) for x in v) if t)
    if isinstance(v, dict):
        return "\n".join(t for t in (text_of(x) for x in v.values()) if t)
    return str(v)


def as_list(x):
    """항목이 하나면 dict, 여러 개면 list 로 온다 — 항상 list 로."""
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def _num(x):
    m = re.search(r"\d+", str(x or ""))
    return int(m.group()) if m else 0


def get_law_article(law_id, jo):
    """법령ID + 조 번호 -> 조문 본문.
    조 번호를 API 로 넘기면 표가 빠질 수 있어 법령 전체를 받아 여기서 고른다.
    법령은 반드시 법령ID 로 부르고(MST 만으로는 '미신청' 안내가 온다),
    target=law(공포본)로 바꾸지 않는다 — 시행본(eflaw)이 현행이다."""
    oc = read_key()
    if not oc:
        return NO_KEY
    law_id = re.sub(r"\D", "", str(law_id)) or str(law_id)
    raw = http_get("https://www.law.go.kr/DRF/lawService.do", {
        "OC": oc, "target": "eflaw", "type": "JSON", "ID": law_id,
    })
    if is_refusal(raw):                    # 안내문은 HTML 이라 json 파싱 전에 먼저 거른다
        return ("[조회 실패] 법령ID %s — 조회 조합이 잘못됐습니다. "
                "인증키 문제가 아니니 키를 다시 입력하지 마세요." % law_id)
    try:
        data = json.loads(raw)
    except ValueError:
        return "[조회 실패] 법령ID %s — 응답이 JSON 이 아닙니다." % law_id
    law = data.get("법령")
    if not isinstance(law, dict):
        return "[조회 실패] 법령ID %s — 법령 전체본을 받지 못했습니다." % law_id

    jo_node = law.get("조문")
    units = as_list(jo_node.get("조문단위")) if isinstance(jo_node, dict) else as_list(jo_node)
    code = jo_code(jo)
    if not re.fullmatch(r"\d{6}", code):
        return "[조문 번호 오류] '%s' — '제38조', '제10조의2' 처럼 적어 주세요." % jo
    want_jo, want_ji = int(code[:4]), int(code[4:])
    sel = [u for u in units if isinstance(u, dict)
           and _num(u.get("조문번호")) == want_jo
           and _num(u.get("조문가지번호")) == want_ji]
    if not sel:
        return ("[조문 없음] %s — 이 법령(법령ID %s)에 해당 조문이 없습니다. "
                "폐지되었거나 조문번호가 틀렸을 수 있습니다." % (jo, law_id))

    out = []
    for u in sel:                          # 조 -> 항 -> 호 -> 목, 들여쓰기로 구분
        body = text_of(u.get("조문내용"))
        if body:
            out.append(body)
        for hang in as_list(u.get("항")):
            if not isinstance(hang, dict):
                continue
            t = text_of(hang.get("항내용"))
            if t:
                out.append("  " + t.replace("\n", "\n  "))
            for ho in as_list(hang.get("호")):
                if not isinstance(ho, dict):
                    continue
                t2 = text_of(ho.get("호내용"))
                if t2:
                    out.append("    " + t2.replace("\n", "\n    "))
                for mok in as_list(ho.get("목")):
                    if not isinstance(mok, dict):
                        continue
                    t3 = text_of(mok.get("목내용"))
                    if t3:
                        out.append("      " + t3.replace("\n", "\n      "))
            # 일부 법령은 목이 호 밑이 아니라 항 바로 밑에 달려 온다 — 빼먹으면 글이 사라진다.
            for mok in as_list(hang.get("목")):
                if not isinstance(mok, dict):
                    continue
                t3 = text_of(mok.get("목내용"))
                if t3:
                    out.append("      " + t3.replace("\n", "\n      "))
    return "\n".join(out)


# -- 이 서버가 내놓는 도구 ------------------------------------------
TOOLS = [
    {
        "name": "ping",
        "description": "서버가 살아 있는지 확인한다. 부르면 pong 을 돌려준다.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "search_law",
        "description": "법령명으로 법령을 검색한다. 결과의 법령ID 를 get_law_article 에 넘긴다.",
        "inputSchema": {
            "type": "object",
            "properties": {"keyword": {"type": "string", "description": "법령명(예: 소득세법)"}},
            "required": ["keyword"],
        },
    },
    {
        "name": "get_law_article",
        "description": "법령ID 와 조 번호로 현행(시행) 조문 본문을 가져온다.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "law_id": {"type": "string", "description": "search_law 결과의 법령ID"},
                "jo": {"type": "string", "description": "조 번호(예: 제38조, 제10조의2)"},
            },
            "required": ["law_id", "jo"],
        },
    },
]


# 조회 자체가 실패한 경우의 안내 머리말 — isError 를 참으로 한다.
# [조문 없음] · [검색결과 없음] 은 "그런 게 없다"는 유효한 답이라 여기에 넣지 않는다(isError 거짓).
FAIL_MARKS = ("[조회 실패]", "[인증키 없음]", "[조문 번호 오류]")


def call_tool(name, args):
    """도구 하나 실행. 예외가 나도 서버가 죽지 않게 감싼다."""
    try:
        if name == "ping":
            return tool_result("pong")
        if name == "search_law":
            text = search_law(str(args.get("keyword", "")).strip())
            return tool_result(text, text.startswith(FAIL_MARKS))
        if name == "get_law_article":
            text = get_law_article(args.get("law_id", ""), args.get("jo", ""))
            return tool_result(text, text.startswith(FAIL_MARKS))
        return tool_result("[오류] 없는 도구: %s" % name, True)
    except Exception as e:                       # 키 값이 섞일 수 있는 상세는 남기지 않는다
        log("도구 오류:", name, type(e).__name__)
        return tool_result("[오류] %s 실행 중 문제가 생겼습니다 (%s)" % (name, type(e).__name__), True)


def handle(req):
    """요청 하나 -> 결과 dict. None = 지원하지 않는 메서드."""
    method = req.get("method", "")
    params = req.get("params") or {}
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "law-axtax", "version": "0.1"},
        }
    if method == "ping":              # 프로토콜 수준 생존 확인 (위의 ping 도구와 별개)
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        return call_tool(params.get("name", ""), params.get("arguments") or {})
    return None


def main():
    log("개인 실습용 도구입니다 (AI 세무실무 강의 실습) — 재배포 금지")
    for line in sys.stdin:            # 한 줄 = JSON-RPC 요청 하나
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            continue                  # 깨진 줄은 조용히 무시
        if "id" not in req:
            continue                  # 알림(notification)에는 절대 답하지 않는다
        result = handle(req)
        if result is None:
            resp = {"jsonrpc": "2.0", "id": req["id"],
                    "error": {"code": -32601,
                              "message": "지원하지 않는 요청: %s" % req.get("method", "")}}
        else:
            resp = {"jsonrpc": "2.0", "id": req["id"], "result": result}
        sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
        sys.stdout.flush()            # 한 줄씩 즉시 내보낸다


if __name__ == "__main__":
    main()
