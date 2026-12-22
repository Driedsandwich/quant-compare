"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const FILES = [
    { id: "a-meta", side: "a", key: "meta", limit: 20000 },
    { id: "a-csv", side: "a", key: "csv", limit: 4000000 },
    { id: "b-meta", side: "b", key: "meta", limit: 20000 },
    { id: "b-csv", side: "b", key: "csv", limit: 4000000 },
  ];
  const FIELD_NAMES = {
    asset_return: "資産リターン", position: "保有率", gross_return: "費用控除前リターン",
    net_return: "費用控除後リターン", entry_turnover: "期首の売買量", exit_turnover: "期末の売買量",
    signal_source_date: "シグナル参照日", cost_bps: "片道費用（bps）", instrument: "対象資産",
    currency: "通貨", calendar: "暦", price_basis: "価格の定義", valuation_start: "開始評価日",
    data_id: "データ ID", code_id: "コード ID", evaluation_period_status: "評価期間の申告",
    search_history_status: "探索履歴の申告", signal_lag_observations: "シグナルの観測ラグ",
    initial_position: "初期保有率", terminal_liquidation: "期末全決済", return_unit: "リターン単位",
    cost_model: "費用モデル", schema_version: "形式のバージョン",
  };
  const ISSUE_NAMES = {
    ENTRY_TURNOVER: "保有率の変化と期首の売買量が合いません。",
    EXIT_TURNOVER: "期末全決済と期末の売買量が合いません。",
    GROSS_ACCOUNTING: "保有率 × 資産リターンと費用控除前リターンが合いません。",
    NET_COST_ACCOUNTING: "申告費用から計算した費用控除後リターンと合いません。",
    SIGNAL_DATE_NOT_BEFORE_RETURN_END: "シグナル参照日がリターン終了日より前ではありません。",
    UNSUPPORTED_POSITION_BINARY_ONLY: "保有率が対象の 0 / 1 ではありません。",
  };
  const VERDICTS = {
    MATCH_WITHIN_TOLERANCE: {
      title: "明細は許容差内で一致", tone: "good",
      next: "申告条件の差も確認してください。一致は、両方に共通する誤りがないことを保証しません。",
    },
    COST_CONDITION_RECONCILED: {
      title: "費用を揃えると差が消える", tone: "good",
      next: "費用条件と、その条件に置き換えた計算を確認してください。唯一の根本原因を確定するものではありません。",
    },
    UNRESOLVED_DIFFERENCES: {
      title: "説明しきれない差があります", tone: "attention",
      next: "差がある項目の最初の日付を起点に、元データ・計算コード・申告条件を確認してください。",
    },
    INPUT_INCONSISTENT: {
      title: "明細と申告条件が整合しません", tone: "invalid",
      next: "下の入力チェックで該当する日付と項目を確認し、明細または条件を修正してから比較してください。",
    },
    CONTEXT_MISMATCH: {
      title: "比較の前提が揃っていません", tone: "attention",
      next: "対象資産・通貨・暦・価格の定義・開始評価日の差を確認し、同じ条件の明細を用意してください。",
    },
    COVERAGE_MISMATCH: {
      title: "明細の日付が揃っていません", tone: "attention",
      next: "両方の CSV の日付を確認してください。日付の切り捨てや補間はせず、比較を保留しています。",
    },
  };
  const state = { ready: false, token: null, version: "0.1.0-beta.1", busy: false,
    revision: 0, controller: null, result: null, report: null, sourceLabel: null,
    feedbackURL: null, consultationEmail: null, consultationURL: null, consultationLabel: null };

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = String(text);
    return element;
  }
  function mode() { return document.querySelector('input[name="source"]:checked').value; }
  function currentCaseLabel() {
    const select = $("sample-case");
    return select.selectedOptions[0] ? select.selectedOptions[0].textContent : "サンプル";
  }
  function validFile(file, spec) { return file && file.size > 0 && file.size <= spec.limit; }
  function fileReadiness() {
    return FILES.filter((spec) => validFile($(spec.id).files[0], spec)).length;
  }
  function updateButton() {
    const source = mode();
    const count = fileReadiness();
    $("compare-button").disabled = !state.ready || state.busy ||
      (source === "sample" ? !$("sample-case").value : count !== 4);
    $("compare-button").classList.toggle("is-loading", state.busy);
    $("compare-button").querySelector(".button-label").textContent = state.busy
      ? "比較しています…" : source === "sample" ? "サンプルで比較" : "この 4 ファイルを比較";
    $("input-status").textContent = !state.ready ? "ローカルサーバーへの接続を確認してください。"
      : state.busy ? "この PC 上で明細を確認しています。"
      : source === "sample" ? "同梱のサンプルを読み込み、そのまま比較します。"
      : count === 4 ? "4 ファイルを選択済み。この PC 上で比較できます。"
      : `サイズ条件を満たすファイル：${count} / 4。残りのファイルを選択してください。`;
  }
  function clearError() {
    $("error-message").replaceChildren();
    $("error-message").hidden = true;
  }
  function clearResult(reason) {
    state.revision += 1;
    if (state.controller) state.controller.abort();
    state.controller = null;
    state.busy = false;
    state.result = null;
    state.report = null;
    $("result-content").replaceChildren();
    $("result-content").hidden = true;
    $("result-downloads").hidden = true;
    $("result-empty").hidden = false;
    $("result-empty").querySelector("p").textContent = reason || "ここに比較結果が表示されます。";
    $("result-source").textContent = "";
    $("result-announcement").textContent = reason || "";
    $("result-section").setAttribute("aria-busy", "false");
    clearError();
    updateButton();
  }
  function switchMode() {
    const own = mode() === "own";
    $("sample-controls").hidden = own;
    $("own-guidance").hidden = !own;
    document.querySelectorAll(".own-file-inputs").forEach((element) => { element.hidden = !own; });
    document.querySelectorAll(".sample-file-info").forEach((element) => { element.hidden = own; });
    clearResult("入力を切り替えました。もう一度比較してください。");
  }
  function updateFile(spec) {
    const file = $(spec.id).files[0];
    const status = $(`${spec.id}-status`);
    const valid = validFile(file, spec);
    status.classList.toggle("invalid", Boolean(file) && !valid);
    $(spec.id).setAttribute("aria-invalid", String(Boolean(file) && !valid));
    status.textContent = !file ? "未選択" : file.size === 0 ? "空のファイルは比較できません。"
      : file.size > spec.limit ? `サイズ上限を超えています（上限 ${spec.limit.toLocaleString("ja-JP")} バイト）。`
      : `${file.name} · ${file.size.toLocaleString("ja-JP")} バイト`;
    clearResult("入力が変わりました。もう一度比較してください。");
  }
  function showError(error) {
    const box = $("error-message");
    box.replaceChildren();
    const side = error.side ? `［${error.side}］` : "";
    box.append(node("strong", "", `${side}${error.message || "比較を完了できませんでした。"}`));
    if (error.hint) box.append(node("p", "", error.hint));
    if (error.code) box.append(node("p", "error-code", error.code));
    box.hidden = false;
    $("result-empty").querySelector("p").textContent = "比較は完了していません。上の内容を確認してください。";
    box.focus({ preventScroll: true });
    box.scrollIntoView({ block: "nearest" });
  }
  async function getJSON(url, options = {}) {
    const response = await fetch(url, { cache: "no-store", credentials: "same-origin", ...options });
    let data;
    try { data = await response.json(); }
    catch (_) { throw { code: "INVALID_RESPONSE", message: "サーバーの応答を読み取れません。", hint: "起動したローカルサーバーのページを開いているか確認してください。" }; }
    if (!response.ok || data.ok === false) {
      throw data.error || { code: `HTTP_${response.status}`, message: "サーバーが比較を受け付けませんでした。", hint: "入力仕様とサーバーの起動状態を確認してください。" };
    }
    return data;
  }
  async function loadInfo() {
    state.ready = false;
    $("reconnect-button").hidden = true;
    $("connection-message").classList.remove("connected");
    $("connection-message").textContent = "ローカルサーバーに接続しています…";
    updateButton();
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const info = await getJSON("/api/info", { signal: controller.signal });
      if (typeof info.csrf_token !== "string" || !info.csrf_token || !Array.isArray(info.cases)) throw new Error("INVALID_INFO");
      state.token = info.csrf_token;
      state.version = typeof info.version === "string" ? info.version : state.version;
      const oldCase = $("sample-case").value;
      $("sample-case").replaceChildren();
      for (const sample of info.cases) {
        if (typeof sample.id !== "string" || typeof sample.label !== "string") continue;
        const option = node("option", "", sample.label);
        option.value = sample.id;
        $("sample-case").append(option);
      }
      const ids = Array.from($("sample-case").options, (option) => option.value);
      if (ids.includes(oldCase)) $("sample-case").value = oldCase;
      else if (ids.includes("cost")) $("sample-case").value = "cost";
      $("sample-case").disabled = ids.length === 0;
      state.ready = true;
      $("version").textContent = state.version;
      $("connection-message").textContent = "ローカルサーバーに接続済み。入力はこの PC 内で処理します。";
      $("connection-message").classList.add("connected");
    } catch (_) {
      $("connection-message").textContent = "ローカルサーバーに接続できません。README の手順で起動してから、接続を確認してください。";
      $("reconnect-button").hidden = false;
    } finally { clearTimeout(timeout); updateButton(); }
  }
  async function readInputFile(file, spec) {
    const bytes = await file.arrayBuffer();
    try {
      // Keep a BOM in the raw string: the shared parser rejects it in JSON and accepts it in CSV.
      return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    } catch (_) {
      const kind = spec.key === "meta" ? "条件 JSON（meta.json）" : "日次明細 CSV（returns.csv）";
      throw {
        code: "INVALID_UTF8", side: spec.side.toUpperCase(),
        message: `${kind} を UTF-8 として読み取れません。`,
        hint: `${kind} を UTF-8 で保存し直し、もう一度選択してください。文字の置換は行っていません。`,
      };
    }
  }
  async function compare() {
    if ($("compare-button").disabled) return;
    clearResult();
    const revision = state.revision;
    const source = mode();
    const selectedCase = $("sample-case").value;
    const sourceLabel = source === "sample" ? `サンプル / ${currentCaseLabel()}` : "自分の 4 ファイル";
    const controller = new AbortController();
    state.controller = controller;
    state.busy = true;
    $("result-section").setAttribute("aria-busy", "true");
    $("result-empty").querySelector("p").textContent = "明細と条件を比較しています…";
    updateButton();
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 60000);
    try {
      let payload;
      if (source === "sample") {
        payload = await getJSON(`/api/sample?case=${encodeURIComponent(selectedCase)}`, { signal: controller.signal });
      } else {
        const selected = FILES.map((spec) => ({ spec, file: $(spec.id).files[0] }));
        if (selected.some(({ spec, file }) => !validFile(file, spec))) {
          throw { code: "INPUT_SIZE", message: "4 ファイルとサイズ条件を確認してください。", hint: "JSON は 20,000 バイト以下、CSV は 4,000,000 バイト以下です。" };
        }
        payload = { a: {}, b: {} };
        // Keep both JSON and CSV as raw text: parsing here could round numeric strings.
        await Promise.all(selected.map(async ({ spec, file }) => { payload[spec.side][spec.key] = await readInputFile(file, spec); }));
      }
      if (revision !== state.revision) return;
      const response = await getJSON("/api/compare", {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": state.token },
        body: JSON.stringify(payload), signal: controller.signal,
      });
      if (revision !== state.revision) return;
      if (!response.result || !Object.hasOwn(VERDICTS, response.result.verdict) || typeof response.report_html !== "string") {
        throw { code: "INVALID_RESULT", message: "比較結果の形式を確認できませんでした。", hint: "ツールを起動し直してから再度比較してください。" };
      }
      state.result = response.result;
      state.report = response.report_html;
      state.sourceLabel = sourceLabel;
      renderResult(response.result);
      if (!$("feedback-tried").value) $("feedback-tried").value = source;
    } catch (error) {
      if (revision !== state.revision) return;
      if (error.name === "AbortError" && !timedOut) return;
      showError(error.code && error.message ? error : {
        code: timedOut ? "TIMEOUT" : "CONNECTION_ERROR",
        message: timedOut ? "60 秒以内に比較が完了しませんでした。" : "比較中にサーバーとの接続が切れました。",
        hint: "ローカルサーバーの起動状態を確認してから、もう一度比較してください。",
      });
    } finally {
      clearTimeout(timeout);
      if (revision === state.revision) {
        state.busy = false;
        state.controller = null;
        $("result-section").setAttribute("aria-busy", "false");
        updateButton();
      }
    }
  }
  function textValue(value) {
    if (value === null || value === undefined) return "未設定";
    if (typeof value === "object") return JSON.stringify(value);
    return String(value);
  }
  function number(value, digits = 6) {
    return typeof value === "number" && Number.isFinite(value)
      ? (Math.abs(value) >= 1e10 ? value.toExponential(digits)
        : value.toLocaleString("ja-JP", { minimumFractionDigits: digits, maximumFractionDigits: digits })) : "—";
  }
  function percent(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) return "—";
    if (Math.abs(value) < 1e306) return number(value * 100);
    const [coefficient, exponent] = value.toExponential(6).split("e");
    return `${coefficient}e+${Number(exponent) + 2}`;
  }
  function table(headers, rows) {
    const wrapper = node("div", "table-scroll");
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    const tableElement = node("table");
    const thead = node("thead");
    const headerRow = node("tr");
    headers.forEach((label) => { const th = node("th", "", label); th.scope = "col"; headerRow.append(th); });
    thead.append(headerRow);
    const tbody = node("tbody");
    rows.forEach((row) => {
      const tr = node("tr", row.mismatch ? "mismatch" : "");
      row.cells.forEach((cell) => {
        const td = node("td", cell.numeric ? "numeric" : "", cell.text);
        if (cell.detail) td.append(node("span", "field-name", cell.detail));
        tr.append(td);
      });
      tbody.append(tr);
    });
    tableElement.append(thead, tbody);
    wrapper.append(tableElement);
    return wrapper;
  }
  function detail(title, caption) {
    const section = node("section", "result-detail");
    const heading = node("div", "detail-heading");
    heading.append(node("h3", "", title));
    if (caption) heading.append(node("span", "", caption));
    section.append(heading);
    return section;
  }
  function appendTable(section, headers, rows, label) {
    const wrapper = table(headers, rows);
    wrapper.setAttribute("aria-label", `${label}。横にスクロールできます。`);
    section.append(wrapper);
  }
  function renderResult(result) {
    const content = $("result-content");
    content.replaceChildren();
    const verdict = VERDICTS[result.verdict];
    const summary = node("div", `verdict ${verdict.tone}`);
    summary.append(node("div", "verdict-kicker", result.verdict), node("h3", "", verdict.title), node("p", "", result.explanation));
    const next = node("p", "next-action");
    next.append(node("strong", "", "次に確認すること"), document.createTextNode(verdict.next));
    summary.append(next);
    content.append(summary);
    const context = node("div", "context-line");
    const labels = Array.isArray(result.labels) ? result.labels : ["A", "B"];
    context.append(node("span", "", `A：${textValue(labels[0])}`), node("span", "", `B：${textValue(labels[1])}`));
    if (Array.isArray(result.rows_count)) context.append(node("span", "", `明細行数 A ${result.rows_count[0]} / B ${result.rows_count[1]}`));
    if (Array.isArray(result.period)) context.append(node("span", "", `${result.period[0]} 〜 ${result.period[1]}`));
    content.append(context);
    const blocked = ["INPUT_INCONSISTENT", "CONTEXT_MISMATCH", "COVERAGE_MISMATCH"].includes(result.verdict);
    if (!blocked && result.totals && [result.totals.A, result.totals.B, result.totals.B_minus_A_pp].every(Number.isFinite)) {
      const totals = node("div", "totals");
      totals.append(node("p", "totals-caption", "期間リターン / 費用控除後"));
      const dl = node("dl", "totals-grid");
      [["A", `${percent(result.totals.A)} %`], ["B", `${percent(result.totals.B)} %`], ["差（B − A）", `${number(result.totals.B_minus_A_pp)} ポイント`]].forEach(([label, value]) => {
        const cell = node("div", "total-cell");
        cell.append(node("dt", "", label), node("dd", "", value));
        dl.append(cell);
      });
      totals.append(dl, node("p", "total-note", "画面の期間リターンは小数点以下 6 桁に丸め、大きな値は指数表記にします。判定には丸め前の値を使います。"));
      content.append(totals);
    } else if (blocked) {
      content.append(node("p", "no-difference", "比較を保留しているため、期間リターンと明細の数値差は表示しません。入力・条件・日付を先に確認してください。"));
    }
    if (result.counterfactual && !blocked) {
      const cf = result.counterfactual;
      const panel = node("div", "counterfactual");
      panel.append(node("h3", "", "費用条件を揃えた再計算"), node("p", "", textValue(cf.change)));
      panel.append(node("p", "data-line", `費用 ${textValue(cf.cost_bps)} bps · 期間リターン ${percent(cf.total_return)} %`));
      panel.append(node("p", "data-line", `最大日次残差 ${textValue(cf.max_daily_residual)} · 再計算 ${textValue(cf.runs)} 回`));
      content.append(panel);
    }
    if (result.field_differences && !blocked) {
      const entries = Object.entries(result.field_differences);
      const section = detail("日次明細の差", "件数は各項目で差があった日数");
      section.append(node("p", "detail-note", "0 件は許容差内の一致です。シグナル参照日は日付の一致を確認します。"));
      const rows = entries.slice(0, 30).map(([key, value]) => ({ mismatch: value.count > 0, cells: [
        { text: Object.hasOwn(FIELD_NAMES, key) ? FIELD_NAMES[key] : key, detail: Object.hasOwn(FIELD_NAMES, key) ? key : null },
        { text: `${value.count} 件`, numeric: true }, { text: value.first_date || "—", numeric: true },
      ] }));
      appendTable(section, ["項目", "差がある日数", "最初の日付"], rows, "日次明細の差");
      if (entries.length > 30) section.append(node("p", "cap-note", `全 ${entries.length} 項目中、先頭 30 項目を表示。全件は結果 JSON で確認できます。`));
      content.append(section);
    }
    const metadata = Object.entries(result.metadata_differences || {});
    const metaSection = detail("申告条件の差", `${metadata.length} 項目`);
    if (!metadata.length) metaSection.append(node("p", "no-difference", "明細のラベルを除き、申告条件に差はありません。"));
    else {
      let trimmed = false;
      const trim = (value) => { const text = textValue(value); if (text.length > 500) { trimmed = true; return `${text.slice(0, 500)}…`; } return text; };
      const rows = metadata.slice(0, 30).map(([key, pair]) => ({ cells: [
        { text: Object.hasOwn(FIELD_NAMES, key) ? FIELD_NAMES[key] : trim(key), detail: Object.hasOwn(FIELD_NAMES, key) ? key : null },
        { text: trim(pair[0]) }, { text: trim(pair[1]) },
      ] }));
      appendTable(metaSection, ["申告項目", "A", "B"], rows, "申告条件の差");
      if (metadata.length > 30 || trimmed) metaSection.append(node("p", "cap-note", `全 ${metadata.length} 項目中、先頭 ${Math.min(metadata.length, 30)} 項目を表示。長い項目名・値は 500 文字で省略。全件・全文は結果 JSON で確認できます。`));
    }
    content.append(metaSection);
    const issues = result.input_issues || {};
    const issueCount = ["A", "B"].reduce((sum, side) => sum + (Array.isArray(issues[side]) ? issues[side].length : 0), 0);
    const issueSection = detail("入力チェック", `${issueCount} 件の不整合`);
    if (issueCount === 0) issueSection.append(node("p", "no-difference", "このツールが対象とする日次の会計・費用・日付のチェックでは、不整合は見つかりませんでした。"));
    else {
      const rows = [];
      ["A", "B"].forEach((side) => {
        (Array.isArray(issues[side]) ? issues[side] : []).slice(0, 50).forEach((issue) => rows.push({ mismatch: true, cells: [
          { text: side, numeric: true }, { text: issue.date || "—", numeric: true },
          { text: ISSUE_NAMES[issue.code] || issue.code, detail: issue.code },
        ] }));
      });
      appendTable(issueSection, ["明細", "日付", "確認が必要な内容"], rows, "入力チェック");
      if (rows.length < issueCount) issueSection.append(node("p", "cap-note", `全 ${issueCount} 件中 ${rows.length} 件を表示（A / B それぞれ先頭 50 件まで）。全件は結果 JSON で確認できます。`));
    }
    content.append(issueSection);
    $("result-empty").hidden = true;
    content.hidden = false;
    $("result-downloads").hidden = false;
    $("result-source").textContent = state.sourceLabel;
    $("result-announcement").textContent = `比較が完了しました。${verdict.title}。`;
    $("result-title").focus({ preventScroll: true });
    $("result-section").scrollIntoView({ block: "start" });
  }
  function download(content, filename, mime) {
    const url = URL.createObjectURL(new Blob([content], { type: mime }));
    const link = node("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function stamp() { return new Date().toISOString().replace(/[:.]/g, "-"); }
  function httpsURL(value) {
    if (typeof value !== "string" || !value) return null;
    try { const url = new URL(value); return url.protocol === "https:" && !url.username && !url.password ? url : null; }
    catch (_) { return null; }
  }
  function updateFeedbackDestination() {
    const consultation = $("feedback-kind").value === "consultation";
    $("consultation-fields").hidden = !consultation;
    $("feedback-link").hidden = consultation || !state.feedbackURL;
    $("consultation-link").hidden = !consultation || !(state.consultationURL || state.consultationEmail);
    if (consultation && state.consultationURL) {
      $("feedback-endpoint").textContent = `相談先：${state.consultationLabel || state.consultationURL.host}。リンク先のプロフィールのメッセージのボタンから送ってください。下書きは自動入力・送信されません。`;
    } else if (consultation && state.consultationEmail) {
      $("feedback-endpoint").textContent = `相談先：${state.consultationEmail}。クリックするとメール作成画面が開きます。下書きは自動入力・送信されません。`;
    } else if (!consultation && state.feedbackURL) {
      $("feedback-endpoint").textContent = `窓口：${state.feedbackURL.host}。リンクを開いた先で、送る内容を確認してください。下書きは自動送信されません。`;
    } else {
      $("feedback-endpoint").textContent = "窓口は README の「感想・個別診断の相談」にあります。下書きはここで保存できます。";
    }
  }
  async function loadConfig() {
    try {
      const config = await getJSON("/release_config.json");
      const repository = httpsURL(config.repository_url);
      if (repository) { $("repository-link").href = repository.href; $("repository-link").hidden = false; }
      state.feedbackURL = httpsURL(config.feedback_url);
      if (state.feedbackURL) $("feedback-link").href = state.feedbackURL.href;
      state.consultationURL = httpsURL(config.consultation_url);
      if (state.consultationURL) {
        state.consultationLabel = typeof config.consultation_label === "string" ? config.consultation_label.slice(0, 80) : null;
        const link = $("consultation-link");
        link.href = state.consultationURL.href;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = state.consultationURL.host === "x.com" ? "X のプロフィールを開く ↗" : "相談の窓口を開く ↗";
      }
      const email = config.consultation_email;
      if (!state.consultationURL && typeof email === "string" && /^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$/.test(email)) {
        state.consultationEmail = email;
        $("consultation-link").href = `mailto:${encodeURIComponent(email)}?subject=${encodeURIComponent("Quant Compare β の相談")}`;
      }
    } catch (_) { /* Missing release configuration leaves a local draft-only workflow. */ }
    updateFeedbackDestination();
  }
  function saveFeedback(event) {
    event.preventDefault();
    const consultation = $("feedback-kind").value === "consultation";
    const tried = $("feedback-tried");
    const values = [
      "Quant Compare β フィードバック下書き", `バージョン：${state.version}`,
      `内容：${consultation ? "個別の相談" : "使い勝手のフィードバック"}`,
      `試したもの：${tried.value ? tried.selectedOptions[0].textContent : "未選択"}`, "",
      "困った点：", $("feedback-problem").value.trim() || "（未記入）", "",
      "役に立った点：", $("feedback-useful").value.trim() || "（未記入）",
    ];
    if (consultation) values.push("", "相談したいこと：", $("feedback-request").value.trim() || "（未記入）", "", `予算の目安：${$("feedback-budget").value.trim() || "未定"}`);
    values.push("", "この下書きに入力ファイル・比較結果・明細のラベルは自動添付していません。", "共有前に、個人情報・認証情報・機密情報が含まれないことを確認してください。", "");
    download(values.join("\n"), `quant-compare-feedback-${stamp()}.txt`, "text/plain;charset=utf-8");
    $("feedback-status").textContent = "下書きのダウンロードを開始しました。外部には送信していません。";
  }

  document.querySelectorAll('input[name="source"]').forEach((input) => input.addEventListener("change", switchMode));
  $("sample-case").addEventListener("change", () => clearResult("サンプルを変更しました。もう一度比較してください。"));
  FILES.forEach((spec) => $(spec.id).addEventListener("change", () => updateFile(spec)));
  $("compare-button").addEventListener("click", compare);
  $("reconnect-button").addEventListener("click", loadInfo);
  $("download-json").addEventListener("click", () => { if (state.result) download(`${JSON.stringify(state.result, null, 2)}\n`, `quant-compare-result-${stamp()}.json`, "application/json;charset=utf-8"); });
  $("download-html").addEventListener("click", () => { if (state.report) download(state.report, `quant-compare-report-${stamp()}.html`, "text/html;charset=utf-8"); });
  $("feedback-kind").addEventListener("change", updateFeedbackDestination);
  $("feedback-form").addEventListener("submit", saveFeedback);
  loadInfo();
  loadConfig();
})();
