import { CommonModule } from '@angular/common';
import { Component } from '@angular/core';
import { ThemeService } from '../app/theme.service';

@Component({
  selector: 'app-theme-toggle',
  standalone: true,
  imports: [CommonModule],
  template: `
    <button
      type="button"
      class="pi-theme-toggle"
      [class.pi-toggle-dark]="themeService.theme() === 'dark'"
      (click)="toggle()"
      [attr.aria-pressed]="themeService.theme() === 'dark'"
      [attr.aria-label]="themeService.theme() === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'"
      [attr.title]="themeService.theme() === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'"
    >
      <span class="pi-toggle-thumb" aria-hidden="true">
        <svg *ngIf="themeService.theme() === 'light'" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <path d="M21 12.8A8.5 8.5 0 1 1 11.2 3a6.6 6.6 0 0 0 9.8 9.8z" />
        </svg>
        <svg *ngIf="themeService.theme() === 'dark'" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.65 17.65l1.42 1.42M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.65 6.35l1.42-1.42" />
        </svg>
      </span>
    </button>
  `,
})
export class ThemeToggle {
  constructor(readonly themeService: ThemeService) {
    this.themeService.init();
  }

  toggle(): void {
    this.themeService.toggle();
  }
}
