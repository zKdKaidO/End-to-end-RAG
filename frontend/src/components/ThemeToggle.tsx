import { Moon, Sun } from "lucide-react";
import type { Theme } from "../theme";

type ThemeToggleProps = {
  theme: Theme;
  onToggle: () => void;
  className?: string;
  showLabel?: boolean;
};

export function ThemeToggle({
  theme,
  onToggle,
  className,
  showLabel = false,
}: ThemeToggleProps) {
  const isLight = theme === "light";
  const label = isLight ? "Use dark theme" : "Use light theme";

  return (
    <button data-zkd-theme-toggle="true"
      type="button"
      className={className}
      aria-label={label}
      title={label}
      onClick={onToggle}
    >
      {isLight ? <Moon size={16} /> : <Sun size={16} />}
      {showLabel ? <span>{isLight ? "Dark" : "Light"}</span> : null}
    </button>
  );
}

