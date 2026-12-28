// Office Script "Export sheets for site".
// Run it from Power Automate (Excel Online (Business) > Run script) on SELECTED REPORTS STATUS.xlsx.
// It returns one text value: a JSON list of chunks. Each chunk becomes one GitHub repository_dispatch
// event (event type excel-sheet) whose client_payload is the chunk, and scripts/excel_sync.py on GitHub
// puts the chunks back together into data/excel/<sheet>.json.
//
// sinceDays: for the long daily sheets only the last sinceDays days are sent, and GitHub swaps just those
// days into what it already holds. Use a big number (for example 5000) once to send everything.
// WELLS always sends at least its own days value (10), so a bigger sinceDays still widens it.
//
// received: the text of data/excel/_fp.json from GitHub ({sheet: fingerprint} of what GitHub holds in full).
// A sheet is sent only when its fingerprint differs, so an unchanged workbook sends nothing, and a sheet whose
// last delivery was incomplete is sent again. Pass "{}" (or an empty text) to send every sheet.

interface SheetSpec {
  name: string;
  window: boolean;
  days?: number; // overrides sinceDays for this sheet
}

const MAX_CHARS = 38000; // keeps every GitHub event under its size limit

function isDateFormat(fmt: string): boolean {
  const f = fmt.replace(/\[[^\]]*\]/g, "").replace(/"[^"]*"/g, "").replace(/\\./g, "");
  return /[dmy]/i.test(f) && !/[#0?]/.test(f);
}

function isoFromSerial(serial: number): string {
  return new Date(Math.round((serial - 25569) * 86400000)).toISOString().substring(0, 10);
}

// short fingerprint of a text (cyrb53, two 32 bit halves)
function fingerprint(str: string): string {
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < str.length; i++) {
    const ch = str.charCodeAt(i);
    h1 = Math.imul(h1 ^ ch, 2654435761);
    h2 = Math.imul(h2 ^ ch, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (h2 >>> 0).toString(16).padStart(8, "0") + (h1 >>> 0).toString(16).padStart(8, "0");
}

// The long daily sheets: only the recent rows are read, however far down the formulas run. Column B's last filled row is the end of the data.
function recentRange(ws: ExcelScript.Worksheet, since: string): ExcelScript.Range { const text = ws.getRange("B:B").getUsedRange(true); const heads = ws.getRange("1:1").getUsedRange(true); if (!text || !heads) { return undefined; } const end = text.getRowIndex() + text.getRowCount(); let from = end; let top = ""; while (from > 1 && (top === "" || top >= since)) { from = Math.max(1, from - 500); const cell = ws.getRangeByIndexes(from, 0, 1, 1).getValue(); top = typeof cell === "number" && cell > 0 ? isoFromSerial(cell) : ""; } return end > from ? ws.getRangeByIndexes(from, 0, end - from, heads.getColumnCount()) : undefined; }

function main(workbook: ExcelScript.Workbook, received: string, sinceDays: number = 3): string {
  let have: { [sheet: string]: string } = {};
  try {
    const parsed: object = JSON.parse(received || "{}") as object;
    if (parsed && typeof parsed === "object") {
      have = parsed as { [sheet: string]: string };
    }
  } catch (e) {
    have = {};
  }
  const specs: SheetSpec[] = [
    { name: "JV REPORT", window: true },
    { name: "LAND AND SWAMP", window: true },
    { name: "PRODUCTION SUMMARY", window: true },
    { name: "WELLS", window: true, days: 10 },
    { name: "production plan", window: false },
    { name: "Value Realisation", window: false },
    { name: "Debt Profile", window: false },
    { name: "DECISION", window: false },
    { name: "Budget - Actual", window: false },
    { name: "Value Details", window: false }
  ];

  // Lagos time is UTC+1
  const lagosNow = new Date(Date.now() + 3600000);
  const sinceFor = (days: number): string => new Date(lagosNow.getTime() - days * 86400000).toISOString().substring(0, 10);
  const run = lagosNow.toISOString().replace(/[-:T]/g, "").substring(0, 12) + Math.floor(Math.random() * 1296).toString(36);
  const out: object[] = [];

  for (const spec of specs) {
    const ws = workbook.getWorksheet(spec.name);
    if (!ws) {
      continue;
    }
    const recent = spec.window && !spec.days;
    const range = recent ? recentRange(ws, sinceFor(sinceDays)) : ws.getUsedRange(true);
    if (!range) {
      continue;
    }
    const top = recent ? ws.getRangeByIndexes(0, 0, 1, range.getColumnCount()) : range;
    const values = recent ? top.getValues().concat(range.getValues()) : range.getValues();
    const formats = recent ? top.getNumberFormats().concat(range.getNumberFormats()) : range.getNumberFormats();
    if (values.length === 0) {
      continue;
    }
    const header = values[0].map((v) => String(v).trim());
    let dateCol = -1;
    for (let c = 0; c < header.length; c++) {
      if (/^(date|report date)$/i.test(header[c])) {
        dateCol = c;
        break;
      }
    }
    const useWindow = spec.window && dateCol >= 0;
    const since = sinceFor(spec.days !== undefined ? Math.max(spec.days, sinceDays) : sinceDays);

    const rows: (string | number)[][] = [];
    let carry = "";
    for (let r = 1; r < values.length; r++) {
      const row: (string | number)[] = [];
      let filled = false;
      for (let c = 0; c < header.length; c++) {
        const v = values[r][c];
        let cell: string | number = "";
        if (typeof v === "number") {
          cell = isDateFormat(String(formats[r][c])) ? isoFromSerial(v) : v;
        } else if (typeof v === "boolean") {
          cell = v ? "TRUE" : "FALSE";
        } else if (v !== null && v !== undefined) {
          cell = String(v);
        }
        if (cell !== "" && c !== dateCol) {
          filled = true;
        }
        row.push(cell);
      }
      if (useWindow && dateCol >= 0) {
        const d = String(row[dateCol]).substring(0, 10);
        if (d) {
          carry = d;
        }
        if (!filled) {
          continue;
        }
        if (carry && carry < since) {
          continue;
        }
      } else if (!filled && (dateCol < 0 || row[dateCol] === "")) {
        continue;
      }
      rows.push(row);
    }

    // skip a sheet GitHub already holds exactly as it is now
    const fp = fingerprint(JSON.stringify([spec.name, useWindow ? "window" : "replace", header, rows]));
    if (have[spec.name] === fp) {
      continue;
    }

    // split into chunks that stay under MAX_CHARS
    const chunks: (string | number)[][][] = [];
    let cur: (string | number)[][] = [];
    let size = 0;
    for (const row of rows) {
      const len = JSON.stringify(row).length + 1;
      if (cur.length > 0 && size + len > MAX_CHARS) {
        chunks.push(cur);
        cur = [];
        size = 0;
      }
      cur.push(row);
      size += len;
    }
    chunks.push(cur); // an empty last chunk still tells GitHub the window is empty
    for (let i = 0; i < chunks.length; i++) {
      out.push({
        sheet: spec.name,
        mode: useWindow ? "window" : "replace",
        since: useWindow ? since : "",
        datecol: dateCol < 0 ? 0 : dateCol,
        run: run,
        part: i + 1,
        parts: chunks.length,
        header: header,
        fp: fp,
        rows: chunks[i]
      });
    }
  }
  return JSON.stringify(out);
}
