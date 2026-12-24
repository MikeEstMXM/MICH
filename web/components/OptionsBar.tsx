import { Icon } from "./Icon";

/** The app bar of the private pages: backtest, paper, compose and sentiment are real pages, so the tabs are links (specs: design/paper, design/composer). */
export function OptionsBar({ current, theme, flipTheme }: { current: "backtest" | "paper" | "compose" | "sentiment"; theme: string; flipTheme: () => void }) {
  return (
    <header className="appbar appbar--sticky">
      <a className="appbar-home" href="https://g1zoolu.com">
        <img src="/ds/dusk-logo.svg" alt="" width={24} height={24} />
        <span>home</span>
      </a>
      <a className="appbar-title" href="/">
        <span className="appbar-name">MICH</span>
        <i className="thread" aria-hidden="true" />
      </a>
      <div className="appbar-actions">
        <span className="appbar-label">options</span>
        <button className="appbar-icon" onClick={flipTheme} aria-label={theme === "dark" ? "Switch to Day" : "Switch to Dusk"}><Icon name={theme === "dark" ? "sun-light" : "half-moon"} size={24} /></button>
      </div>
      <nav className="appbar-tabs opt-tabs" aria-label="Options">
        <a href="/options" aria-current={current === "backtest" ? "page" : undefined}>backtest</a>
        <a href="/options/paper" aria-current={current === "paper" ? "page" : undefined}>paper</a>
        <a href="/options/compose" aria-current={current === "compose" ? "page" : undefined}>compose</a>
        <a href="/options/sentiment" aria-current={current === "sentiment" ? "page" : undefined}>sentiment</a>
      </nav>
    </header>
  );
}
