/**
 * Aptus Bad-Word Detector (FR & EN)
 * Automatically erases profanity/insults when the user presses Space
 * in <input>, <textarea>, or contenteditable (including Quill .ql-editor).
 */
(function () {
  "use strict";

  // Normalized (lowercase, accent-free) whole-word FR & EN bad words list
  const BAD_WORDS = new Set([
    // Français
    "merde", "putain", "pute", "connard", "connasse", "con", "conne",
    "salope", "salaud", "encule", "enculer", "fdp", "ntm", "batard",
    "enfoire", "bordel", "nique", "niquer", "ta gueule", "tg", "pd",
    "tapette", "pouffiasse", "petasse", "abruti", "abrutie", "debile",
    "cretin", "cretine", "ordure", "fumier", "couillon", "couille",
    "bite", "chatte", "branleur", "branleuse", "emmerdeur", "emmerdeuse",
    "casse-couilles", "foutre", "chier",
    // English
    "fuck", "fucking", "fucker", "fucked", "fck", "shit", "shitty",
    "bullshit", "bitch", "bitches", "asshole", "bastard", "dick",
    "dickhead", "cock", "pussy", "cunt", "whore", "slut", "motherfucker",
    "mf", "stfu", "wtf", "dumbass", "jackass", "idiot", "moron",
    "retard", "retarded", "loser", "suck", "sucks", "crap", "damn",
    "prick", "wanker", "twat", "douchebag", "scumbag"
  ]);

  let lastToastAt = 0;

  function normalizeWord(word) {
    return (word || "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/^[^a-z0-9-]+|[^a-z0-9-]+$/g, "");
  }

  function isBadWord(word) {
    const norm = normalizeWord(word);
    if (!norm) return false;
    return BAD_WORDS.has(norm);
  }

  function notifyBlocked() {
    const now = Date.now();
    if (now - lastToastAt < 2500) return;
    lastToastAt = now;
    if (window.Toast && typeof window.Toast.fire === "function") {
      window.Toast.fire({
        icon: "warning",
        title: "Langage inapproprié détecté : le mot a été supprimé."
      });
    }
  }

  function handleTextInput(el) {
    if (el.readOnly || el.disabled || el.dataset.noProfanityFilter !== undefined) return;
    const val = el.value;
    if (!val) return;

    const pos = el.selectionStart;
    if (pos == null || pos === 0) return;

    // Trigger when the character just before cursor is a space or non-breaking space
    const charBefore = val[pos - 1];
    if (charBefore !== " " && charBefore !== "\u00a0") return;

    const beforeSpace = val.slice(0, pos - 1);
    const match = beforeSpace.match(/([^\s]+)$/);
    if (!match) return;

    const lastWord = match[1];
    if (!isBadWord(lastWord)) return;

    const wordStart = pos - 1 - lastWord.length;
    const newVal = val.slice(0, wordStart) + val.slice(pos);
    el.value = newVal;
    el.setSelectionRange(wordStart, wordStart);
    notifyBlocked();
  }

  function handleContentEditable(root) {
    if (root.dataset.noProfanityFilter !== undefined) return;
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return;

    const range = sel.getRangeAt(0);
    if (!range.collapsed) return;

    const node = range.startContainer;
    if (!node || node.nodeType !== Node.TEXT_NODE) return;

    const text = node.textContent || "";
    const offset = range.startOffset;
    if (offset === 0) return;

    const charBefore = text[offset - 1];
    if (charBefore !== " " && charBefore !== "\u00a0") return;

    const beforeSpace = text.slice(0, offset - 1);
    const match = beforeSpace.match(/([^\s]+)$/);
    if (!match) return;

    const lastWord = match[1];
    if (!isBadWord(lastWord)) return;

    const wordStart = offset - 1 - lastWord.length;
    node.textContent = text.slice(0, wordStart) + text.slice(offset);

    const newRange = document.createRange();
    newRange.setStart(node, wordStart);
    newRange.collapse(true);
    sel.removeAllRanges();
    sel.addRange(newRange);
    notifyBlocked();
  }

  function isEligibleInput(el) {
    if (!el) return false;
    if (el.tagName === "TEXTAREA") return true;
    if (el.tagName === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      return t === "text" || t === "search";
    }
    return false;
  }

  document.addEventListener("input", function (e) {
    const target = e.target;
    if (isEligibleInput(target)) {
      handleTextInput(target);
      return;
    }
    const editable = target && target.closest ? target.closest('[contenteditable="true"]') : null;
    if (editable) {
      handleContentEditable(editable);
    }
  });
})();
