const itemForm = document.querySelector("#itemForm");
const privateClueGroup = document.querySelector("#privateClueGroup");
const privateClueInput = document.querySelector("#privateClue");
const matchList = document.querySelector("#matchList");
const matchCount = document.querySelector("#matchCount");
const reportCount = document.querySelector("#reportCount");
const verificationForm = document.querySelector("#verificationForm");
const verificationAnswer = document.querySelector("#verificationAnswer");
const verificationMessages = document.querySelector("#verificationMessages");
const imageInput = document.querySelector("#itemImage");
const imageLabel = imageInput.closest(".file-dropzone").querySelector("strong");
let selectedMatch = null;

async function requestJson(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || "The request could not be completed.");
  }
  return result;
}

function addMessage(text, className) {
  const message = document.createElement("div");
  message.className = `msg ${className}`;
  message.textContent = text;
  verificationMessages.append(message);
  verificationMessages.scrollTop = verificationMessages.scrollHeight;
}

function formatDate(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString();
}

function makeItemBox(item, reportType) {
  const box = document.createElement("div");
  box.className = "item-box";

  const tag = document.createElement("span");
  tag.className = `tag tag-${reportType}`;
  tag.textContent = reportType === "lost" ? "LOST REPORT" : "FOUND LOG";

  const title = document.createElement("h3");
  title.textContent = item.title;

  const meta = document.createElement("p");
  meta.className = "meta";
  meta.textContent = `${item.location} · ${formatDate(item.occurredAt)}`;

  box.append(tag, title, meta);
  if (item.description) {
    const description = document.createElement("p");
    description.className = "item-description";
    description.textContent = item.description;
    box.append(description);
  }
  return box;
}

function renderMatches(matches) {
  matchCount.textContent = String(matches.length);
  matchList.replaceChildren();

  if (matches.length === 0) {
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "No potential matches yet. Submit both a lost report and a found report to compare them.";
    matchList.append(empty);
    selectedMatch = null;
    return;
  }

  matches.forEach((match) => {
    const card = document.createElement("article");
    card.className = "match-card";

    const score = document.createElement("span");
    score.className = "match-score";
    score.textContent = `Similarity: ${match.score}%`;

    const comparison = document.createElement("div");
    comparison.className = "match-comparison";
    comparison.append(
      makeItemBox(match.lost, "lost"),
      Object.assign(document.createElement("div"), {
        className: "match-connector",
        textContent: "⇄",
      }),
      makeItemBox(match.found, "found"),
    );

    const choose = document.createElement("button");
    choose.type = "button";
    choose.className = "btn-secondary match-select";
    choose.textContent = "Verify this match";
    choose.addEventListener("click", () => {
      selectedMatch = match;
      document.querySelectorAll(".match-card").forEach((entry) => {
        entry.classList.remove("selected-match");
      });
      card.classList.add("selected-match");
      verificationAnswer.focus();
      addMessage(
        `Selected ${match.lost.title}. Enter the private clue from its lost-item report.`,
        "msg-ai",
      );
    });

    card.append(score, comparison, choose);
    matchList.append(card);
  });
}

async function refreshDashboard() {
  const [matchResult, stats] = await Promise.all([
    requestJson("/api/matches"),
    requestJson("/api/stats"),
  ]);
  renderMatches(matchResult.matches);
  reportCount.textContent = String(stats.reports);
}

async function readImage(file) {
  if (!file) return null;
  if (!["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
    throw new Error("Choose a JPG, PNG, or WEBP image.");
  }
  if (file.size > 3 * 1024 * 1024) {
    throw new Error("The image must be no larger than 3 MB.");
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(reader.result));
    reader.addEventListener("error", () => reject(new Error("The image could not be read.")));
    reader.readAsDataURL(file);
  });
}

document.querySelectorAll('input[name="reportType"]').forEach((input) => {
  input.addEventListener("change", () => {
    const isLostReport = document.querySelector('input[name="reportType"]:checked').value === "lost";
    privateClueGroup.hidden = !isLostReport;
    privateClueInput.required = isLostReport;
  });
});

imageInput.addEventListener("change", () => {
  imageLabel.textContent = imageInput.files[0]?.name || "Click to upload item photo";
});

itemForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = itemForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  try {
    const reportType = document.querySelector('input[name="reportType"]:checked').value;
    const imageData = await readImage(imageInput.files[0]);
    const result = await requestJson("/api/items", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reportType,
        title: document.querySelector("#itemTitle").value,
        location: document.querySelector("#itemLocation").value,
        occurredAt: document.querySelector("#itemTime").value,
        description: document.querySelector("#itemDesc").value,
        privateClue: reportType === "lost" ? privateClueInput.value : "",
        imageData,
      }),
    });
    itemForm.reset();
    imageLabel.textContent = "Click to upload item photo";
    privateClueGroup.hidden = false;
    privateClueInput.required = true;
    addMessage(`${reportType === "lost" ? "Lost report" : "Found report"} saved: ${result.item.title}.`, "msg-ai");
    await refreshDashboard();
  } catch (error) {
    window.alert(error.message);
  } finally {
    submitButton.disabled = false;
  }
});

verificationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!selectedMatch) {
    addMessage("Select a potential match before verifying ownership.", "msg-ai");
    return;
  }

  const answer = verificationAnswer.value;
  addMessage(answer, "msg-user");
  verificationAnswer.value = "";
  const submitButton = verificationForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  try {
    const result = await requestJson(`/api/matches/${encodeURIComponent(selectedMatch.lost.id)}/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer, foundId: selectedMatch.found.id }),
    });
    if (result.verified) {
      addMessage(`Ownership verified. Handover PIN: ${result.pin}. Pickup location: ${result.pickupLocation}.`, "msg-ai msg-success");
    } else {
      addMessage(result.message, "msg-ai");
    }
  } catch (error) {
    addMessage(error.message, "msg-ai");
  } finally {
    submitButton.disabled = false;
  }
});

refreshDashboard().catch((error) => {
  matchList.textContent = `Could not connect to the backend: ${error.message}`;
});
