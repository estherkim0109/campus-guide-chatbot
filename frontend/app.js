// 캠퍼스 길잡이 웹 화면: 질문을 POST /chat 으로 보내고 답변과 출처를 표시
const config = window.CAMPUS_GUIDE_CONFIG || {};
const API_URL = (config.apiBaseUrl || "").replace(/\/$/, "") + "/chat";

const form = document.getElementById("ask-form");
const input = document.getElementById("question");
const button = document.getElementById("ask-btn");
const statusEl = document.getElementById("status");
const resultEl = document.getElementById("result");
const answerEl = document.getElementById("answer");
const sourcesEl = document.getElementById("sources");
const metaEl = document.getElementById("meta");

let sessionId = null; // 같은 화면에서 이어지는 질문은 같은 대화로 처리

document.querySelectorAll(".chip").forEach((chip) =>
  chip.addEventListener("click", () => { input.value = chip.textContent; form.requestSubmit(); })
);

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
});

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = input.value.trim();
  if (!question) return;
  if (!config.apiBaseUrl || config.apiBaseUrl.includes("<api-id>")) {
    return showError("config.js에 API 주소가 설정되지 않았어요.");
  }

  setLoading(true);
  try {
    const res = await fetch(API_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(sessionId ? { question, session_id: sessionId } : { question }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `서버 오류 (${res.status})`);
    sessionId = data.session_id || sessionId;
    render(data);
    statusEl.textContent = "";
  } catch (err) {
    showError(err.message === "Failed to fetch"
      ? "서버에 연결하지 못했어요. 네트워크나 CORS 설정을 확인해 주세요."
      : err.message);
  } finally {
    setLoading(false);
  }
});

function setLoading(on) {
  button.disabled = on;
  button.textContent = on ? "답변 중…" : "질문하기";
  statusEl.className = "status";
  if (on) statusEl.textContent = "학교 문서에서 관련 내용을 찾고 있어요…";
}

function showError(msg) {
  statusEl.className = "status error";
  statusEl.textContent = msg;
}

function render(data) {
  answerEl.replaceChildren();
  const parts = data.parts || [];
  const joined = parts.map((p) => p.text).join("");
  const squash = (s) => (s || "").replace(/\s+/g, "");
  // 답변 조각을 이어 붙인 것이 전체 답변과 같으면 조각마다 출처 번호를 붙여 표시
  if (parts.length && squash(joined) === squash(data.answer)) {
    parts.forEach((p) => {
      answerEl.append(document.createTextNode(p.text));
      p.source_ids.forEach((id) => {
        const sup = document.createElement("sup");
        const a = document.createElement("a");
        a.href = `#source-${id}`;
        a.textContent = `[${id}]`;
        sup.append(a);
        answerEl.append(sup);
      });
    });
  } else {
    answerEl.textContent = data.answer || "";
  }

  sourcesEl.replaceChildren();
  const sources = data.sources || [];
  if (!sources.length) {
    const li = document.createElement("li");
    li.textContent = "이 답변에 연결된 출처 문서가 없어요.";
    sourcesEl.append(li);
  }
  sources.forEach((s) => {
    const li = document.createElement("li");
    li.id = `source-${s.id}`;
    const title = document.createElement("span");
    title.className = "title";
    title.textContent = s.title;
    li.append(title);
    if (s.page) {
      const page = document.createElement("span");
      page.className = "page";
      page.textContent = `${s.page}쪽`;
      li.append(page);
    }
    const ex = document.createElement("span");
    ex.className = "excerpt";
    ex.textContent = s.excerpt;
    li.append(ex);
    sourcesEl.append(li);
  });

  metaEl.textContent = data.latency_ms ? `응답 시간 ${(data.latency_ms / 1000).toFixed(1)}초` : "";
  resultEl.hidden = false;
}
