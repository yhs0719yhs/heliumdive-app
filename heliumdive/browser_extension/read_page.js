// Put into a page when the app asks. Gives its text in the order of the document and changes nothing.
(() => {
  "use strict";
  const MOST = 300000;
  const LONGEST_MS = 1500;
  const SKIP = new Set(["script", "style", "noscript", "template", "head", "title", "desc", "defs", "datalist", "object"]);
  const FIELDS = new Set(["input", "textarea", "select"]);
  const CELLS = new Set(["cell", "gridcell", "columnheader", "rowheader"]);
  const SECRET = /password|cc-|one-time-code/;
  const SECRET_NAME = /passw|pwd|cvc|cvv|card.?n(o|um)/i;
  const FULL = {};
  const began = performance.now();

  let lines = [];
  let line = "";
  let total = 0;
  let problem = "";

  function put(text) {
    if (line === "" || line.endsWith(" ")) text = text.trimStart();
    if (!text) return;
    line += text;
    total += text.length;
    if (total > MOST) throw FULL;
  }

  function end() {
    const text = line.trimEnd();
    if (text) lines.push(text);
    line = "";
  }

  // What the function writes, as lines of its own.
  function apart(write) {
    const [oldLines, oldLine] = [lines, line];
    lines = [];
    line = "";
    try {
      write();
      end();
      return lines;
    } catch (error) {
      end();
      if (error === FULL) for (const one of lines) oldLines.push(one);
      throw error;
    } finally {
      lines = oldLines;
      line = oldLine;
    }
  }

  const short = (text) => (text || "").replace(/\s+/g, " ").trim().slice(0, 100);

  function words(element) {
    let text = "";
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    while (walker.nextNode() && text.length < 300) {
      if (!walker.currentNode.parentElement?.closest("select,textarea,script,style")) text += walker.currentNode.data;
    }
    return short(text);
  }

  function labelOf(field) {
    const by = (field.getAttribute("aria-labelledby") || "").split(/\s+/).filter(Boolean);
    const root = field.getRootNode();
    return (
      Array.from(field.labels || [], words).filter(Boolean).join(" ") ||
      short(by.map((id) => root.getElementById?.(id)).filter(Boolean).map(words).join(" ")) ||
      short(field.getAttribute("aria-label")) || short(field.getAttribute("placeholder")) ||
      short(field.title) || short(field.name) || field.type
    );
  }

  function putField(field, style) {
    const type = field.type;
    if (type === "hidden" || type === "image") return;
    if (type === "submit" || type === "button" || type === "reset") return put(` [${short(field.value) || type}] `);
    const secret = type === "password" || SECRET.test((field.getAttribute("autocomplete") || "").toLowerCase()) ||
      SECRET_NAME.test(`${field.name} ${field.id}`) || style.webkitTextSecurity !== "none";
    let value;
    if (secret) value = "(hidden)";
    else if (type === "checkbox" || type === "radio") value = field.checked ? "checked" : "not checked";
    else if (field.localName === "select") value = Array.from(field.selectedOptions, (option) => option.label).join(", ");
    else value = field.value.trim().replace(/\s*\n\s*/g, " ⏎ ");
    put(` [${labelOf(field)}: ${value}] `);
  }

  function children(node) {
    if (node.localName === "slot") {
      const given = node.assignedNodes();
      if (given.length) return given;
    }
    return (node.shadowRoot || node).childNodes;
  }

  function walkAll(nodes, style) {
    for (const node of nodes) walk(node, style);
  }

  function putRow(cells) {
    const parts = cells.map((cell) => apart(() => walk(cell)));
    // Old pages use tables to place whole columns of a page: those stay lines.
    if (parts.some((part) => part.length > 8)) {
      for (const one of parts.flat()) lines.push(one);
    } else {
      const text = parts.map((part) => part.join(" ").replace(/\t/g, " ")).join("\t");
      if (text.trim()) lines.push(text.trimEnd());
    }
  }

  function putFrame(frame) {
    let inside = null;
    try {
      inside = frame.contentDocument;
    } catch {
      // from another site
    }
    end();
    if (inside) {
      if (inside.body) walk(inside.body);
    } else if (frame.offsetWidth > 200 && frame.offsetHeight > 100) {
      put("[a frame from another site is here; its text is not included]");
    }
    end();
  }

  function walk(node, around) {
    if (node.nodeType === 3) {
      if (around.visibility !== "visible") return;
      if (/^(pre|break-spaces)/.test(around.whiteSpace) && node.data.includes("\n")) {
        node.data.split("\n").forEach((part, index) => {
          if (index) end();
          line += part.trimEnd(); // keeps the indentation
          total += part.length;
          if (total > MOST) throw FULL;
        });
      } else put(node.data.replace(/\s+/g, " "));
      return;
    }
    if (node.nodeType !== 1 || SKIP.has(node.localName)) return;
    if (performance.now() - began > LONGEST_MS) {
      problem = "The page is very big; the end of it is missing.";
      throw FULL;
    }
    const style = getComputedStyle(node);
    const display = style.display;
    if (display === "none" || style.contentVisibility === "hidden") return;
    const name = node.localName;
    if (name === "br") return end();
    if (FIELDS.has(name)) return style.visibility === "visible" ? putField(node, style) : undefined;
    if (name === "iframe" || name === "frame") return style.visibility === "visible" ? putFrame(node) : undefined;

    const role = node.getAttribute("role");
    if (/^h[1-6]$/.test(name) || role === "heading") {
      const level = Number(name[1]) || Number(node.getAttribute("aria-level")) || 2;
      const text = apart(() => walkAll(children(node), style)).join(" ");
      end();
      if (text) lines.push("#".repeat(Math.min(level, 6)) + " " + text);
      return;
    }
    if (name === "tr" || role === "row") {
      const cells = Array.from(node.children);
      if (cells.length && cells.every((cell) => /^t[dh]$/.test(cell.localName) || CELLS.has(cell.getAttribute("role")))) {
        end();
        return putRow(cells);
      }
    }
    // Things next to each other in a flex box or a table are apart on the screen, but not in the text.
    const block = !display.startsWith("inline") && display !== "contents";
    if (block) end();
    else if (display !== "inline" && display !== "contents") put(" ");
    if (name === "details" && !node.open) walkAll(Array.from(node.children).filter((x) => x.localName === "summary"), style);
    else walkAll(children(node), style);
    if (block) end();
    else if (display !== "inline" && display !== "contents") put(" ");
  }

  if (document.contentType === "application/pdf") {
    return { text: "", problem: "This is a PDF shown by the browser; its text cannot be read this way." };
  }
  try {
    if (document.body) walk(document.body);
  } catch (error) {
    if (error !== FULL) problem = "A part of the page could not be read.";
    else problem ||= `Only the first ${MOST} characters of the page were read.`;
  }
  end();
  const text = lines.join("\n");
  if (!text) problem ||= "The page has no text: it may still be loading, or consist of pictures.";
  return { text: text.slice(0, MOST), problem };
})();
