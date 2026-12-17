/*
 * BOSS 直聘只读 DOM 提取器。
 * 在 InAppBrowser evaluate 前，将 mode 改为 favorites、detail、chat 或 chatDetail。
 * 选择器来自 2026-11-22 的真实页面验证；页面变化时需要重新适配。
 */
(() => {
  const mode = "favorites";
  const maxChars = 16000;

  const clean = (value) => String(value || "").trim();
  const compact = (value) => clean(value).replace(/\s+/g, " ");
  const text = (root, selector) => clean(root.querySelector(selector)?.innerText);
  const jobIdFromUrl = (value) => {
    const match = String(value || "").match(/\/job_detail\/([^/.?]+)/);
    return match ? match[1] : "";
  };

  if (mode === "favorites") {
    const jobs = Array.from(document.querySelectorAll("li.item-boss")).map((item) => {
      const anchor = item.querySelector("a.name[href*='/job_detail/']");
      const condition = item.querySelector(".job-info p.gray");
      const conditionParts = Array.from(condition?.querySelectorAll("span") || []).map((el) => compact(el.innerText));
      const chatLabel = text(item, ".btn-startchat");
      return {
        job_id: jobIdFromUrl(anchor?.href),
        title: text(item, ".job-name-text"),
        company: text(item, ".company-info b a"),
        hr_name: text(item, ".info-header .img-box h3.name > span:first-child"),
        hr_title: text(item, ".info-header .img-box h3.name > span.gray"),
        description: "",
        location: text(item, ".location em"),
        salary: compact(condition?.firstChild?.textContent),
        experience: conditionParts[0] || "",
        education: conditionParts[1] || "",
        url: anchor?.href || "",
        collected: Boolean(item.querySelector(".btn-like")),
        applied: null,
        status_evidence: chatLabel ? `收藏页按钮：${chatLabel}` : "收藏页未显示沟通按钮",
      };
    }).filter((job) => job.job_id && job.title);
    return { ok: true, mode, url: location.href, count: jobs.length, jobs };
  }

  if (mode === "applied") {
    const items = Array.from(document.querySelectorAll("li.item-boss"));
    const jobs = items.map((item, index) => {
      const anchor = item.querySelector("a.name[href*='/job_detail/']");
      const condition = item.querySelector(".job-info p.gray");
      const conditionParts = Array.from(condition?.querySelectorAll("span") || []).map((el) => compact(el.innerText));
      const closed = compact(items[index + 1]?.innerText).startsWith("职位已关闭");
      return {
        job_id: jobIdFromUrl(anchor?.href),
        title: text(item, ".job-name-text"),
        company: text(item, ".company-info b a"),
        hr_name: text(item, ".info-header .img-box h3.name > span:first-child"),
        hr_title: text(item, ".info-header .img-box h3.name > span.gray"),
        description: "",
        location: text(item, ".location em"),
        salary: compact(condition?.firstChild?.textContent),
        experience: conditionParts[0] || "",
        education: conditionParts[1] || "",
        url: anchor?.href || "",
        collected: null,
        applied: true,
        status_evidence: closed ? "已投递页：职位已关闭" : "已投递页：累计投递简历列表",
      };
    }).filter((job) => job.job_id && job.title);
    const totalApplied = Number(document.body.innerText.match(/累计投递简历数量\s*(\d+)/)?.[1] || jobs.length);
    return { ok: true, mode, url: location.href, count: jobs.length, totalApplied, jobs };
  }

  if (mode === "search") {
    const jobs = Array.from(document.querySelectorAll("li.job-card-box")).map((item) => {
      const anchor = item.querySelector("a.job-name[href*='/job_detail/']");
      const requirements = Array.from(item.querySelectorAll("ul li")).map((el) => compact(el.innerText)).filter(Boolean);
      return {
        job_id: jobIdFromUrl(anchor?.href),
        title: text(item, "a.job-name"),
        company: text(item, ".boss-name"),
        description: "",
        location: text(item, ".company-location"),
        salary: text(item, ".job-salary"),
        experience: requirements.find((value) => /年|应届|经验不限/.test(value)) || "",
        education: requirements.find((value) => /本科|硕士|大专|博士|学历不限|高中|中专/.test(value)) || "",
        url: anchor?.href || "",
        collected: null,
        applied: null,
        status_evidence: "搜索列表只用于初筛；投递、收藏和完整 JD 需进入详情页核验",
      };
    }).filter((job) => job.job_id && job.title && job.company);
    return { ok: true, mode, url: location.href, count: jobs.length, jobs };
  }

  if (mode === "detail") {
    const fullDescription = text(document, ".job-detail-section .job-sec-text");
    const description = fullDescription.slice(0, maxChars);
    const companyCandidates = Array.from(document.querySelectorAll(".company-info"))
      .map((el) => compact(el.innerText))
      .filter(Boolean);
    const company = companyCandidates.find((value) => !value.includes(text(document, "h1"))) || "";
    const statusLabel = text(document, ".job-banner .btn-startchat");
    return {
      ok: Boolean(description),
      mode,
      job_id: jobIdFromUrl(location.href),
      title: text(document, ".job-banner h1") || text(document, "h1"),
      company,
      hr_name: compact(document.querySelector(".job-boss-info h2")?.firstChild?.textContent),
      description,
      location: text(document, ".job-banner .text-city"),
      salary: text(document, ".job-banner .salary"),
      experience: text(document, ".job-banner .text-experiece"),
      education: text(document, ".job-banner .text-degree"),
      url: location.href,
      collected: Boolean(document.querySelector(".job-banner .btn-interest.active")),
      applied: null,
      status_evidence: statusLabel ? `详情页按钮：${statusLabel}` : "详情页未显示沟通按钮",
      truncated: fullDescription.length > maxChars,
    };
  }

  if (mode === "chat") {
    const normalFilter = text(document, ".label-list li.selected > .label-name");
    const moreFilter = text(document, ".more-label li.selected");
    const items = Array.from(document.querySelectorAll(".user-list li, .user-list-content li")).map((item) => {
      const metadataSpans = Array.from(item.querySelectorAll(".name-box > span"));
      return {
        company: compact(metadataSpans.find((el) => !el.classList.contains("name-text"))?.innerText),
        hr_name: text(item, ".name-text"),
        hr_title: compact(metadataSpans.filter((el) => !el.classList.contains("name-text"))[1]?.innerText),
        interaction_type: normalFilter || moreFilter || "全部",
        updated_at: text(item, ".time"),
      };
    }).filter((item) => item.company && item.hr_name);
    return { ok: true, mode, interaction_type: normalFilter || moreFilter || "全部", count: items.length, items };
  }

  if (mode === "chatDetail") {
    const baseSpans = Array.from(document.querySelectorAll(".top-info-content .base-info > span"));
    return {
      ok: Boolean(document.querySelector(".top-info-content")),
      mode,
      company: compact(baseSpans.find((el) => !el.classList.contains("base-title"))?.innerText),
      hr_name: text(document, ".top-info-content .user-info .name-text"),
      hr_title: text(document, ".top-info-content .base-title"),
      job_title: text(document, ".top-info-content .position-name"),
      salary: text(document, ".top-info-content .chat-position-content .salary"),
      location: text(document, ".top-info-content .chat-position-content .city"),
    };
  }

  return { ok: false, error: `不支持的 mode：${mode}` };
})();
