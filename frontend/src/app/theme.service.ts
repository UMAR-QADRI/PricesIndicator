import { DOCUMENT } from '@angular/common';
import { Inject, Injectable, signal } from '@angular/core';

export type ThemeMode = 'light' | 'dark';

@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly storageKey = 'prices-indicator-theme';
  private readonly defaultTheme: ThemeMode = 'light';
  readonly theme = signal<ThemeMode>(this.defaultTheme);

  constructor(@Inject(DOCUMENT) private document: Document) {}

  init(): ThemeMode {
    const theme = this.getStoredTheme() ?? this.defaultTheme;
    this.applyTheme(theme, false);
    return theme;
  }

  getCurrentTheme(): ThemeMode {
    return this.theme();
  }

  toggle(): ThemeMode {
    const next: ThemeMode = this.theme() === 'dark' ? 'light' : 'dark';
    this.applyTheme(next, true);
    return next;
  }

  setTheme(theme: ThemeMode): void {
    this.applyTheme(theme, true);
  }

  private getStoredTheme(): ThemeMode | null {
    try {
      const value = localStorage.getItem(this.storageKey);
      return value === 'dark' || value === 'light' ? value : null;
    } catch {
      return null;
    }
  }

  private applyTheme(theme: ThemeMode, persist: boolean): void {
    this.theme.set(theme);
    const root = this.document.documentElement;
    root.dataset['theme'] = theme;
    root.classList.toggle('dark', theme === 'dark');
    root.style.colorScheme = theme;
    if (persist) {
      try {
        localStorage.setItem(this.storageKey, theme);
      } catch {
        // Ignore storage failures; theme still applies for current session.
      }
    }
  }
}
