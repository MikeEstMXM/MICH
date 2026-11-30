import { ICONS, type IconName } from "@/lib/icons";

/** Iconoir icon, 20px by default (16 inline with small text, 24 in state panels). Markup is static and ours. */
export function Icon({ name, size = 20 }: { name: IconName; size?: 16 | 20 | 24 }) {
  const cls = size === 16 ? "i i-16" : size === 24 ? "i i-24" : "i";
  return (
    <span className={cls} aria-hidden="true">
      <svg viewBox="0 0 24 24" fill="none" strokeWidth="1.5" focusable="false" dangerouslySetInnerHTML={{ __html: ICONS[name] }} />
    </span>
  );
}
