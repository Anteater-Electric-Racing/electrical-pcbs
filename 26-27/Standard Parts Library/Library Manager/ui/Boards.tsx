// Anteater Racing addition: tag parts with the boards they're on, and view each board's parts.
import { CircuitBoard, Download, EyeOff, ListTodo, Plus, RefreshCw, X } from "lucide-react";
import { useState } from "react";
import { api, Library, Part } from "./api";

export type Board = {
  key: string;
  name: string;
  season: string;
  project: string;
  archived: boolean;
  excluded?: boolean; // kept out of the parts library (Boards page > Exclude)
};
export type Usage = Record<string, Record<string, { refs: string; qty: number; source: string }>>;
// appdata/board-parts.json, written by the GitHub Action (and Check schematics)
export type BoardReport = {
  placed: number;
  inLibrary: number;
  error?: string;
  needsMpn: { refs: string; value: string; footprint: string }[];
  problems: { refs: string; value: string; mpn: string; reason: string }[];
};
export type BoardsState = { boards: Board[]; usage: Usage; parts?: Record<string, BoardReport> };

export const inLibrary = (boards: BoardsState | null) => (boards?.boards || []).filter((b) => !b.excluded);

// how many to-do items a board has (each ref needing an MPN, plus each part that can't be added)
export const todoCount = (r?: BoardReport) =>
  !r ? 0 : r.error ? 1 : r.needsMpn.reduce((n, l) => n + l.refs.split(", ").length, 0) + r.problems.length;
export const allTodo = (boards: BoardsState | null) =>
  inLibrary(boards).reduce((n, b) => n + todoCount(boards?.parts?.[b.key]), 0);

const label = (b?: Board) => (b ? `${b.name} · ${b.season}` : "");

export function BoardView({
  board,
  boards,
  library,
  notify,
  onBoards,
  onOpenPart,
  onTodo,
}: {
  board: Board;
  boards: BoardsState;
  library: Library;
  notify: (s: string, e?: boolean) => void;
  onBoards: (b: BoardsState) => void;
  onOpenPart: (p: Part) => void;
  onTodo: (board: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const report = boards.parts?.[board.key];
  const lines = library.parts
    .filter((p) => boards.usage[p.ID]?.[board.key])
    .map((p) => ({ part: p, ...boards.usage[p.ID][board.key] }))
    .sort((a, b) => a.refs.localeCompare(b.refs, undefined, { numeric: true }));
  const total = lines.reduce((n, l) => n + l.qty, 0);
  const exportCSV = () => {
    const q = (s: string) => `"${String(s ?? "").replaceAll('"', '""')}"`;
    const rows = [
      ["Refs", "Qty", "Manufacturer", "MPN", "Description", "Category", "Datasheet"],
      ...lines.map((l) => [
        l.refs, String(l.qty), l.part.Manufacturer, l.part.MPN, l.part.Description,
        l.part.Category.replace(/^components\//, ""), l.part.Datasheet,
      ]),
    ];
    const blob = new Blob([rows.map((r) => r.map(q).join(",")).join("\r\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${board.name} ${board.season} parts.csv`;
    a.click();
  };
  return (
    <div className="content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">
            BOARD · {board.season}{board.archived ? " · ARCHIVED" : ""}{board.excluded ? " · EXCLUDED" : ""}
          </div>
          <h1>
            {board.name} <span>{lines.length}</span>
          </h1>
          <p className="muted">
            {total} part{total === 1 ? "" : "s"} placed from the library
            {board.project ? <> · <code>{board.project}</code></> : " · no KiCad project in the repo yet"}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {board.project && !board.excluded && (
            <button
              className="secondary"
              disabled={busy}
              title="Re-read the schematics now. Parts with an MPN are added to the library by GitHub after you push."
              onClick={async () => {
                setBusy(true);
                try {
                  onBoards(await api("boards/check", {}));
                  notify("Board tags and to-do lists refreshed from the schematics. Publish to share.");
                } catch (e) {
                  notify(String(e), true);
                } finally {
                  setBusy(false);
                }
              }}
            >
              <RefreshCw size={16} /> Check schematics
            </button>
          )}
          <button
            className="secondary"
            disabled={busy}
            title={board.excluded ? "Add this board's parts to the library again" : "Keep this board's parts out of the library"}
            onClick={async () => {
              if (!board.excluded && !window.confirm(
                `Exclude ${label(board)} from the parts library?\n\n` +
                "Its parts won't be added automatically, its schematic tags are removed, and it is hidden " +
                "from the board filters. Parts already in the library stay. You can include it again later.",
              )) return;
              setBusy(true);
              try {
                onBoards(await api("boards/exclude", { board: board.key, excluded: !board.excluded }));
                notify(`${board.name} ${board.excluded ? "is back in" : "is excluded from"} the parts library. Publish to share.`);
              } catch (e) {
                notify(String(e), true);
              } finally {
                setBusy(false);
              }
            }}
          >
            <EyeOff size={16} /> {board.excluded ? "Include in library" : "Exclude from library"}
          </button>
          <button className="primary" disabled={!lines.length} onClick={exportCSV}>
            <Download size={16} /> Export CSV
          </button>
        </div>
      </div>
      {lines.length ? (
        <table className="board-table">
          <thead>
            <tr><th>Refs</th><th>Qty</th><th>Part</th><th>Category</th></tr>
          </thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.part.ID} onClick={() => onOpenPart(l.part)}>
                <td className="mono">{l.refs || "—"}</td>
                <td>{l.qty}</td>
                <td>
                  <strong>{l.part.MPN}</strong>
                  <small>{l.part.Manufacturer} · {l.part.Description}</small>
                </td>
                <td>{l.part.Category.replace(/^components\//, "")}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr><td>Total</td><td>{total}</td><td colSpan={2} /></tr>
          </tfoot>
        </table>
      ) : (
        <div className="info-box">
          <strong>{board.excluded ? "This board is excluded from the parts library" : "No parts tagged on this board yet"}</strong>
          <p>
            {board.excluded
              ? "Click Include in library to add its parts automatically again."
              : <>Open a component and add {board.name} under <em>Used on boards</em>.</>}
          </p>
        </div>
      )}
      {!board.excluded && todoCount(report) > 0 && (
        <div className="info-box todo-link">
          <strong>{todoCount(report)} to-do item{todoCount(report) === 1 ? "" : "s"} on this board</strong>
          <p>Parts that still need an MPN, or can't be added to the library yet.</p>
          <button className="secondary" onClick={() => onTodo(board.key)}>
            <ListTodo size={16} /> Open in To do
          </button>
        </div>
      )}
    </div>
  );
}

function BoardTodo({ report }: { report: BoardReport }) {
  if (report.error) {
    return <div className="info-box"><strong>KiCad couldn't read this board's schematic</strong><p>{report.error}</p></div>;
  }
  const missing = report.needsMpn.reduce((n, l) => n + l.refs.split(", ").length, 0);
  return (
    <>
      {report.problems.length > 0 && (
        <>
          <h3 className="todo-heading">Can't be added yet <span>{report.problems.length}</span></h3>
          <p className="muted">These have an MPN in the schematic, but something needs fixing first.</p>
          <table className="board-table todo">
            <thead><tr><th>Refs</th><th>Value</th><th>MPN</th><th>What to do</th></tr></thead>
            <tbody>
              {report.problems.map((p) => (
                <tr key={p.mpn + p.refs}>
                  <td className="mono">{p.refs}</td><td>{p.value}</td><td className="mono">{p.mpn}</td><td>{p.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {report.needsMpn.length > 0 && (
        <>
          <h3 className="todo-heading">Needs an MPN <span>{missing}</span></h3>
          <p className="muted">
            Add <code>MPN</code> and <code>Manufacturer</code> fields to these symbols in KiCad (Symbol Properties) and
            push: GitHub adds them to the library and tags this board.
          </p>
          <table className="board-table todo">
            <thead><tr><th>Refs</th><th>Value</th><th>Footprint</th></tr></thead>
            <tbody>
              {report.needsMpn.map((n) => (
                <tr key={n.refs}><td className="mono">{n.refs}</td><td>{n.value}</td><td className="mono">{n.footprint || "—"}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </>
  );
}

export function BoardTags({
  part,
  boards,
  notify,
  onBoards,
}: {
  part: Part;
  boards: BoardsState;
  notify: (s: string, e?: boolean) => void;
  onBoards: (b: BoardsState) => void;
}) {
  const initial = Object.entries(boards.usage[part.ID] || {}).map(([board, u]) => ({
    board, refs: u.refs, qty: u.qty ? String(u.qty) : "",
  }));
  const [rows, setRows] = useState(initial);
  const [busy, setBusy] = useState(false);
  const dirty = JSON.stringify(rows) !== JSON.stringify(initial);
  const set = (i: number, k: string, v: string) =>
    setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)));
  return (
    <section className="board-tags">
      <h3><CircuitBoard size={16} /> Used on boards</h3>
      {rows.map((r, i) => (
        <div className="board-tag-row" key={i}>
          <select value={r.board} onChange={(e) => set(i, "board", e.target.value)}>
            <option value="">Choose a board…</option>
            {boards.boards.filter((b) => !b.excluded || b.key === r.board).map((b) => (
              <option key={b.key} value={b.key}>{label(b)}</option>
            ))}
          </select>
          <input
            placeholder="Refs, e.g. R1-R4, R7"
            value={r.refs}
            onChange={(e) => set(i, "refs", e.target.value)}
          />
          <input
            className="qty"
            type="number"
            min={1}
            placeholder="Qty"
            title="Leave blank to count the refs"
            value={r.qty}
            onChange={(e) => set(i, "qty", e.target.value)}
          />
          <button className="text-button" title="Remove" onClick={() => setRows(rows.filter((_, j) => j !== i))}>
            <X size={15} />
          </button>
        </div>
      ))}
      <div style={{ display: "flex", gap: 8 }}>
        <button
          className="secondary"
          onClick={() => setRows([...rows, { board: boards.boards.find((b) => !b.archived && !b.excluded)?.key || "", refs: "", qty: "" }])}
        >
          <Plus size={15} /> Add board
        </button>
        {dirty && (
          <button
            className="primary"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                onBoards(await api("boards/usage", { partID: part.ID, entries: rows }));
                notify("Board tags saved. Publish to share.");
              } catch (e) {
                notify(String(e), true);
              } finally {
                setBusy(false);
              }
            }}
          >
            Save board tags
          </button>
        )}
      </div>
    </section>
  );
}

export function addBoardPrompt(
  boards: BoardsState,
  notify: (s: string, e?: boolean) => void,
  onBoards: (b: BoardsState) => void,
) {
  const season = boards.boards[0]?.season || "26-27";
  const name = window.prompt(
    "New board name (e.g. HVB). Boards with a KiCad project in the repo appear automatically.",
  );
  if (!name) return;
  const s = window.prompt("Season", season);
  if (!s) return;
  api("boards/add", { name, season: s })
    .then((r) => {
      onBoards(r);
      notify(`Added ${name} (${s}). Publish to share.`);
    })
    .catch((e) => notify(String(e), true));
}

const CATEGORY_HIDDEN = /^components\/(generic_models|logos|Connector Accessory)(\/|$)/;

export function FilterBar({
  library,
  boards,
  category,
  boardFilter,
  onCategory,
  onBoard,
}: {
  library: Library;
  boards: BoardsState | null;
  category: string;
  boardFilter: string;
  onCategory: (c: string) => void;
  onBoard: (b: string) => void;
}) {
  const [showEmpty, setShowEmpty] = useState(false);
  const parts = library.parts.filter((p) => p.Type !== "accessory");
  const count = (c: string) => parts.filter((p) => p.Category === c || p.Category.startsWith(c + "/")).length;
  const cats = library.categories
    .filter((c) => c !== "components" && !CATEGORY_HIDDEN.test(c) && c.split("/").length === 2)
    .map((c) => ({ c, n: count(c) }));
  const shown = cats.filter((x) => x.n > 0 || showEmpty || x.c === category);
  const empty = cats.filter((x) => x.n === 0).length;
  const season = boards?.boards[0]?.season;
  const current = inLibrary(boards).filter((b) => b.season === season);
  const older = inLibrary(boards).filter((b) => b.season !== season);
  const tagged = (key: string) => parts.filter((p) => boards?.usage[p.ID]?.[key]).length;
  return (
    <div className="filter-bar">
      <div className="filter-row">
        <span className="filter-label">Category</span>
        <button className={"chip " + (!category ? "on" : "")} onClick={() => onCategory("")}>
          All <b>{parts.length}</b>
        </button>
        {shown.map(({ c, n }) => (
          <button
            key={c}
            className={"chip " + (category === c ? "on" : "") + (n ? "" : " empty")}
            onClick={() => onCategory(category === c ? "" : c)}
          >
            {c.split("/").pop()} <b>{n}</b>
          </button>
        ))}
        {empty > 0 && (
          <button className="chip ghost" onClick={() => setShowEmpty(!showEmpty)}>
            {showEmpty ? "Hide empty" : `+${empty} empty`}
          </button>
        )}
      </div>
      {boards && (
        <div className="filter-row">
          <span className="filter-label">Board</span>
          <button className={"chip " + (!boardFilter ? "on" : "")} onClick={() => onBoard("")}>
            All boards
          </button>
          {current.map((b) => (
            <button
              key={b.key}
              className={"chip board " + (boardFilter === b.key ? "on" : "")}
              onClick={() => onBoard(boardFilter === b.key ? "" : b.key)}
            >
              <CircuitBoard size={13} /> {b.name} <b>{tagged(b.key)}</b>
            </button>
          ))}
          {older.length > 0 && (
            <select
              className="chip-select"
              value={older.some((b) => b.key === boardFilter) ? boardFilter : ""}
              onChange={(e) => onBoard(e.target.value)}
            >
              <option value="">Older seasons…</option>
              {older.map((b) => (
                <option key={b.key} value={b.key}>{label(b)}</option>
              ))}
            </select>
          )}
        </div>
      )}
    </div>
  );
}

// Anteater Racing: the To do tab — every included board's open items in one place
export function TodoView({
  boards,
  focus,
  onFocus,
  onBoards,
  onOpenBoard,
  notify,
}: {
  boards: BoardsState;
  focus: string;
  onFocus: (board: string) => void;
  onBoards: (b: BoardsState) => void;
  onOpenBoard: (board: string) => void;
  notify: (s: string, e?: boolean) => void;
}) {
  const [busy, setBusy] = useState(false);
  const list = inLibrary(boards).filter((b) => boards.parts?.[b.key]);
  const shown = list.filter((b) => !focus || b.key === focus);
  const open = shown.filter((b) => todoCount(boards.parts?.[b.key]) > 0);
  return (
    <div className="content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">BOARDS</div>
          <h1>To do <span className="count">{allTodo(boards)}</span></h1>
          <p>
            What the schematics still need before their parts can go in the library. GitHub refreshes
            this on every push; Check schematics refreshes it on your computer.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
          <select aria-label="Board" style={{ minWidth: 220 }} value={focus} onChange={(e) => onFocus(e.target.value)}>
            <option value="">All boards</option>
            {list.map((b) => (
              <option key={b.key} value={b.key}>
                {b.name} · {b.season} ({todoCount(boards.parts?.[b.key])})
              </option>
            ))}
          </select>
          <button
            className="secondary"
            disabled={busy}
            title="Re-read every board's schematics now"
            onClick={async () => {
              setBusy(true);
              try {
                onBoards(await api("boards/check", {}));
                notify("To-do lists refreshed from the schematics. Publish to share.");
              } catch (e) {
                notify(String(e), true);
              } finally {
                setBusy(false);
              }
            }}
          >
            <RefreshCw size={16} /> {busy ? "Checking…" : "Check schematics"}
          </button>
        </div>
      </div>
      {open.length === 0 && (
        <div className="info-box">
          <strong>Nothing to do</strong>
          <p>Every placed part {focus ? "on this board " : ""}is in the library or has what it needs.</p>
        </div>
      )}
      {open.map((b) => {
        const r = boards.parts![b.key];
        return (
          <section className="todo-board" key={b.key}>
            <div className="todo-board-heading">
              <h2>
                {b.name} <span className="count">{todoCount(r)}</span>
              </h2>
              <span className="muted">
                {r.inLibrary}/{r.placed} placed parts are from the library
              </span>
              <button className="text-button" onClick={() => onOpenBoard(b.key)}>
                Open board
              </button>
            </div>
            <BoardTodo report={r} />
          </section>
        );
      })}
    </div>
  );
}

export function BoardsOverview({
  boards,
  library,
  showOld,
  onToggleOld,
  onOpen,
  onAdd,
}: {
  boards: BoardsState;
  library: Library;
  showOld: boolean;
  onToggleOld: () => void;
  onOpen: (key: string) => void;
  onAdd: () => void;
}) {
  const season = boards.boards[0]?.season;
  const all = boards.boards.filter((b) => showOld || b.season === season);
  const list = all.filter((b) => !b.excluded);
  const excluded = all.filter((b) => b.excluded);
  const stats = (key: string) => {
    const lines = library.parts.filter((p) => boards.usage[p.ID]?.[key]);
    return { parts: lines.length, qty: lines.reduce((n, p) => n + boards.usage[p.ID][key].qty, 0) };
  };
  const card = (b: Board) => {
    const s = stats(b.key);
    const r = boards.parts?.[b.key];
    const todo = b.excluded ? 0 : todoCount(r);
    return (
      <button
        key={b.key}
        className={"board-card" + (b.archived || b.excluded ? " archived" : "")}
        onClick={() => onOpen(b.key)}
      >
        <div className="board-card-top">
          <CircuitBoard size={20} />
          <span className="season">{b.excluded ? "excluded" : b.season}</span>
        </div>
        <strong>{b.name}</strong>
        <span className="board-card-stats">
          {s.parts} part{s.parts === 1 ? "" : "s"} · {s.qty} placed{todo ? ` · ${todo} to do` : ""}
        </span>
        <small>{b.project ? b.project.split("/").slice(1).join("/") : "No KiCad project yet"}</small>
      </button>
    );
  };
  return (
    <div className="content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">SEASON {season}</div>
          <h1>Boards <span className="count">{list.length}</span></h1>
          <p>
            Every board in the repo. Parts with an MPN on these boards are added to the library
            automatically; open a board to see its parts and what still needs an MPN.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          {boards.boards.some((b) => b.season !== season) && (
            <button className="secondary" onClick={onToggleOld}>
              {showOld ? "Hide older seasons" : "Show older seasons"}
            </button>
          )}
          <button className="primary" onClick={onAdd}>
            <Plus size={16} /> Add board
          </button>
        </div>
      </div>
      <div className="board-grid">{list.map(card)}</div>
      {excluded.length > 0 && (
        <>
          <h3 className="todo-heading">Not in the parts library <span>{excluded.length}</span></h3>
          <p className="muted">Excluded boards. Open one and click Include in library to add its parts again.</p>
          <div className="board-grid">{excluded.map(card)}</div>
        </>
      )}
    </div>
  );
}
