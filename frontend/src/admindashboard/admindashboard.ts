import { fullName, deliveryEmail } from '../input-rules';

import { CommonModule } from '@angular/common';
import { Component, OnInit } from '@angular/core';
import {
  FormBuilder,
  FormGroup,
  FormsModule,
  ReactiveFormsModule,
  Validators
} from '@angular/forms';
import { Router } from '@angular/router';
import {
  AdminAnalytics,
  AdminLoginHistory,
  AdminOverview,
  AdminUser,
  AdminUserStatus,
  AdminUserUpdate,
  AuthServ,
  AuthUser,
  ScraperInfo
} from '../auth-serv';
import { ThemeToggle } from '../app/theme-toggle';

type AdminView = 'listings' | 'overview' | 'scrapers' | 'users' | 'analytics';

interface UsageSegment {
  id: string;
  name: string;
  count: number;
  percentage: number;
  dashArray: string;
  dashOffset: number;
  color: string;
}

interface ActivityPoint {
  date: string;
  count: number;
  x: number;
  y: number;
}

@Component({
  selector: 'app-admin-dashboard',
  standalone: true,
  imports: [CommonModule, FormsModule, ReactiveFormsModule, ThemeToggle],
  templateUrl: './admindashboard.html'
})
export class AdminDashboard implements OnInit {
  readonly maxProductLimit = 100;
  productLimitDraft: Record<string, number | null> = {};
  limitSaveId: string | null = null;
  readonly maxCacheDays = 3650;
  rows: import('../auth-serv').Listing[] = [];
  listingTitle = '';
  listingSource = '';
  listingOffset = 0;
  moreListings = false;
  listingBusy = false;
  listingMessage = '';

  review(offset = 0, message = ''): void {
    if (this.listingBusy) return;
    this.listingBusy = true;
    this.listingMessage = message;
    this.auth.listings(this.listingTitle, this.listingSource, offset).subscribe({
      next: page => {
        this.listingBusy = false;
        if (!page.items.length && offset) return this.review(offset - 25, message);
        this.rows = page.items;
        this.moreListings = page.more;
        this.listingOffset = offset;
      },
      error: () => {
        this.rows = [];
        this.moreListings = this.listingBusy = false;
        this.listingOffset = 0;
        this.listingMessage = message + ' Unable to load listings. Try again.';
      }
    });
  }

  removeListing(row: import('../auth-serv').Listing): void {
    if (this.listingBusy || !window.confirm('Remove ' + row.title + ' from ' + row.source +
      ' (#' + row.id + ') including its reviews and price history?')) return;
    this.listingBusy = true;
    this.auth.removeListing(row.id).subscribe({
      next: () => {
        this.listingBusy = false;
        this.review(this.listingOffset, 'Listing removed.');
      },
      error: () => {
        this.listingBusy = false;
        this.listingMessage = 'Unable to remove listing. Refresh and try again.';
      }
    });
  }

  activeView: AdminView = 'overview';
  user: AuthUser | null = null;
  loading = true;
  errorMessage = '';

  overview: AdminOverview | null = null;
  overviewLoading = false;
  overviewError = '';

  analytics: AdminAnalytics | null = null;
  analyticsLoading = false;
  analyticsError = '';
  analyticsDays = 30;
  readonly analyticsRangeOptions = [7, 30, 90];
  private readonly usageColors = [
    'var(--pi-chart-1)',
    'var(--pi-chart-2)',
    'var(--pi-chart-3)',
    'var(--pi-chart-4)',
    'var(--pi-chart-5)'
  ];

  users: AdminUser[] = [];
  usersLoading = false;
  usersError = '';
  successMessage = '';
  actionError = '';

  searchTerm = '';
  statusFilter: AdminUserStatus | 'all' = 'all';
  page = 1;
  pageSize = 10;
  total = 0;
  pages = 1;
  actionUserId: number | null = null;

  scrapers: ScraperInfo[] = [];
  scrapersLoading = false;
  scrapersError = '';
  scraperActionId: string | null = null;
  toggleNotice: { id: string; text: string } | null = null;
  scraperMessage = '';
  scraperActionError = '';
  cacheDaysDraft: Record<string, number> = {};
  cacheSaveId: string | null = null;

  editForm: FormGroup;
  editUser: AdminUser | null = null;
  editError = '';
  saving = false;

  deleteUser: AdminUser | null = null;
  deleting = false;
  deleteError = '';

  detailsUser: AdminUser | null = null;
  loginHistory: AdminLoginHistory | null = null;
  historyLoading = false;
  historyError = '';

  constructor(
    private fb: FormBuilder,
    private auth: AuthServ,
    private router: Router
  ) {
    this.editForm = this.fb.group({
      name: ['', [Validators.required, fullName]],
      email: ['', [Validators.required, deliveryEmail]]
    });
  }

  ngOnInit(): void {
    this.loadAdminAccess();
  }

  loadAdminAccess(): void {
    this.loading = true;
    this.errorMessage = '';

    // This endpoint checks the user's role on the backend.
    this.auth.checkAdminAccess().subscribe({
      next: (response) => {
        this.user = response.user;
        this.loading = false;
        this.loadOverview();
        this.loadUsers();
        this.loadScrapers();
        this.loadAnalytics();
      },
      error: (error) => {
        this.loading = false;

        if (error.status === 401) {
          this.auth.clearSession();
          void this.router.navigate(['/auth']);
          return;
        }

        if (error.status === 403) {
          void this.router.navigate(['/dashboard']);
          return;
        }

        this.errorMessage =
          'Unable to verify admin access. Please try again.';
      }
    });
  }

  setActiveView(view: AdminView): void {
    this.activeView = view;
    if (view === 'listings') {
      if (!this.scrapers.length) this.loadScrapers();
      this.review();
    }
    if (view === 'overview') {
      this.loadOverview();
    }
    if (view === 'analytics' && !this.analytics) {
      this.loadAnalytics();
    }
    if (view === 'users' && this.users.length === 0) {
      this.loadUsers();
    }
    if (view === 'scrapers' && this.scrapers.length === 0) {
      this.loadScrapers();
    }
  }

  loadOverview(): void {
    this.overviewLoading = true;
    this.overviewError = '';

    this.auth.getAdminOverview().subscribe({
      next: (overview) => {
        this.overview = overview;
        this.overviewLoading = false;
      },
      error: (error) => {
        this.overviewLoading = false;
        this.overviewError = this.apiErrorMessage(
          error,
          'Unable to load the admin overview.'
        );
      }
    });
  }

  loadAnalytics(): void {
    this.analyticsLoading = true;
    this.analyticsError = '';

    this.auth.getAdminAnalytics(this.analyticsDays).subscribe({
      next: (analytics) => {
        this.analytics = analytics;
        this.analyticsLoading = false;
      },
      error: (error) => {
        this.analyticsLoading = false;
        this.analyticsError = this.apiErrorMessage(
          error,
          'Unable to load scraper analytics.'
        );
      }
    });
  }

  loadUsers(): void {
    this.usersLoading = true;
    this.usersError = '';

    this.auth.getAdminUsers({
      search: this.searchTerm,
      status: this.statusFilter,
      page: this.page,
      pageSize: this.pageSize
    }).subscribe({
      next: (response) => {
        this.users = response.items;
        this.total = response.total;
        this.page = response.page;
        this.pages = response.pages;
        this.usersLoading = false;
      },
      error: (error) => {
        this.usersLoading = false;
        this.usersError = this.apiErrorMessage(
          error,
          'Unable to load users. Please try again.'
        );
      }
    });
  }

  onSearchSubmit(): void {
    this.page = 1;
    this.loadUsers();
  }

  onStatusFilterChange(): void {
    this.page = 1;
    this.loadUsers();
  }

  clearSearch(): void {
    this.searchTerm = '';
    this.page = 1;
    this.loadUsers();
  }

  refreshUsers(): void {
    this.loadUsers();
  }

  loadScrapers(): void {
    this.scrapersLoading = true;
    this.scrapersError = '';
    this.scraperActionError = '';

    this.auth.getScrapers().subscribe({
      next: (response) => {
        this.scrapers = response.scrapers;
        this.productLimitDraft = Object.fromEntries(
          response.scrapers.map(scraper => [scraper.id, scraper.product_limit ?? 10])
        );
        this.cacheDaysDraft = Object.fromEntries(
          response.scrapers.map((scraper) => [
            scraper.id,
            scraper.cache_days
          ])
        );
        this.scrapersLoading = false;
      },
      error: (error) => {
        this.scrapersLoading = false;
        this.scrapers = [];
        this.scrapersError = this.apiErrorMessage(
          error,
          'Unable to load scrapers. Please try again.'
        );
      }
    });
  }

  trackScraperId(_index: number, scraper: ScraperInfo): string {
    return scraper.id;
  }

  toggleScraper(scraper: ScraperInfo): void {
    if (this.scraperActionId !== null) {
      return;
    }

    this.scraperActionId = scraper.id;
    this.toggleNotice = null;
    this.scraperMessage = '';
    this.scraperActionError = '';

    this.auth.updateScraperStatus(scraper.id, !scraper.enabled).subscribe({
      next: (updated) => {
        this.scraperActionId = null;
        this.scrapers = this.scrapers.map((item) =>
          item.id === updated.id ? updated : item
        );
        this.cacheDaysDraft[updated.id] = updated.cache_days;
        this.toggleNotice = {
          id: updated.id,
          text: `${updated.name} ${updated.enabled ? 'enabled' : 'disabled'} successfully.`
        };
        this.loadOverview();
        this.loadAnalytics();
      },
      error: (error) => {
        this.scraperActionId = null;
        this.scraperActionError = this.apiErrorMessage(
          error,
          'Unable to update this scraper.'
        );
      }
    });
  }

  saveProductLimit(scraper: ScraperInfo): void {
    if (this.limitSaveId !== null) return;
    const value = this.productLimitDraft[scraper.id];
    this.scraperMessage = '';
    this.scraperActionError = '';
    if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > this.maxProductLimit) {
      this.scraperActionError = 'Enter a whole number from 1 to 100.';
      return;
    }
    this.limitSaveId = scraper.id;
    this.auth.updateScraperSettings(scraper.id, { product_limit: value }).subscribe({
      next: updated => {
        this.limitSaveId = null;
        this.scrapers = this.scrapers.map(item => item.id === updated.id
          ? { ...item, product_limit: updated.product_limit } : item);
        this.productLimitDraft[updated.id] = updated.product_limit ?? value;
        this.scraperMessage = `${updated.name} product limit saved as ${updated.product_limit ?? value}.`;
      },
      error: error => {
        this.limitSaveId = null;
        this.scraperActionError = this.apiErrorMessage(error, 'Unable to save the product limit.');
      }
    });
  }

  saveCacheDays(scraper: ScraperInfo): void {
    if (this.cacheSaveId !== null) {
      return;
    }

    const raw = Number(this.cacheDaysDraft[scraper.id]);
    if (
      !Number.isFinite(raw) ||
      raw < 1 ||
      raw > this.maxCacheDays ||
      !Number.isInteger(raw)
    ) {
      this.scraperActionError =
        `Cache duration must be a whole number between 1 and ${this.maxCacheDays} days.`;
      return;
    }

    this.cacheSaveId = scraper.id;
    this.scraperMessage = '';
    this.scraperActionError = '';

    this.auth.updateScraperSettings(scraper.id, { cache_days: raw }).subscribe({
      next: (updated) => {
        this.cacheSaveId = null;
        this.scrapers = this.scrapers.map((item) =>
          item.id === updated.id ? updated : item
        );
        this.cacheDaysDraft[updated.id] = updated.cache_days;
        this.scraperMessage =
          `${updated.name} cache now lasts ${updated.cache_days} days.`;
        this.loadOverview();
        this.loadAnalytics();
      },
      error: (error) => {
        this.cacheSaveId = null;
        this.scraperActionError = this.apiErrorMessage(
          error,
          'Unable to save the cache duration.'
        );
      }
    });
  }

  setAnalyticsDays(days: number): void {
    if (this.analyticsDays === days) {
      return;
    }
    this.analyticsDays = days;
    this.loadAnalytics();
  }

  get analyticsTotalExecutions(): number {
    return this.analytics?.totals.total_executions ?? 0;
  }

  get usageSegments(): UsageSegment[] {
    let offset = 0;
    return (this.analytics?.distribution ?? []).map((item, index) => {
      const percentage = this.analyticsTotalExecutions
        ? (item.count / this.analyticsTotalExecutions) * 100
        : 0;
      const segment: UsageSegment = {
        id: item.id,
        name: item.name,
        count: item.count,
        percentage: Math.round(percentage * 10) / 10,
        dashArray: `${percentage} ${100 - percentage}`,
        dashOffset: -offset,
        color: this.usageColors[index % this.usageColors.length]
      };
      offset += percentage;
      return segment;
    });
  }

  analyticsMaxExecutions(): number {
    return Math.max(
      1,
      ...(this.analytics?.distribution ?? []).map((item) => item.count)
    );
  }

  analyticsBarPercent(count: number): number {
    return Math.max(
      count > 0 ? 4 : 0,
      Math.round((count / this.analyticsMaxExecutions()) * 100)
    );
  }

  keywordBarPercent(count: number): number {
    const max = Math.max(
      1,
      ...(this.analytics?.top_keywords ?? []).map((item) => item.count)
    );
    return Math.max(4, Math.round((count / max) * 100));
  }

  get activityPoints(): ActivityPoint[] {
    const rows = this.analytics?.activity ?? [];
    const maxCount = Math.max(1, ...rows.map((row) => row.count));
    return rows.map((row, index) => ({
      date: row.date,
      count: row.count,
      x: rows.length <= 1 ? 0 : (index / (rows.length - 1)) * 100,
      y: 42 - (row.count / maxCount) * 34
    }));
  }

  get activityPolyline(): string {
    return this.activityPoints
      .map((point) => `${point.x},${point.y}`)
      .join(' ');
  }

  get activityAreaPolyline(): string {
    const line = this.activityPolyline;
    return line ? `0,44 ${line} 100,44` : '';
  }

  get activityPeak(): number {
    return Math.max(
      0,
      ...(this.analytics?.activity ?? []).map((row) => row.count)
    );
  }

  activityDateLabel(value: string): string {
    const date = new Date(`${value}T00:00:00Z`);
    return Number.isNaN(date.getTime())
      ? value
      : date.toLocaleDateString(undefined, {
          month: 'short',
          day: 'numeric',
          timeZone: 'UTC'
        });
  }

  goToPage(page: number): void {
    if (page < 1 || page > this.pages || page === this.page) {
      return;
    }

    this.page = page;
    this.loadUsers();
  }

  isSelf(user: AdminUser | null): boolean {
    return Boolean(this.user && user && this.user.id === user.id);
  }

  openEdit(user: AdminUser): void {
    this.editUser = user;
    this.editError = '';
    this.editForm.reset({
      name: user.name,
      email: user.email
    });
  }

  closeEdit(): void {
    this.editUser = null;
    this.editError = '';
    this.saving = false;
  }

  saveEdit(): void {
    if (!this.editUser || this.saving) {
      return;
    }

    if (this.editForm.invalid) {
      this.editForm.markAllAsTouched();
      return;
    }

    const values = this.editForm.getRawValue() as {
      name: string;
      email: string;
    };
    const name = values.name.trim();
    const email = values.email.trim();

    if (!name) {
      this.editError = 'Name is required.';
      return;
    }

    const emailChanged =
      email.toLowerCase() !== this.editUser.email.toLowerCase();
    const payload: AdminUserUpdate = { name, email };

    this.saving = true;
    this.editError = '';
    this.successMessage = '';

    this.auth.updateAdminUser(this.editUser.id, payload).subscribe({
      next: (updated) => {
        this.saving = false;
        this.successMessage = emailChanged
          ? 'User updated. The new email address must be verified before the user can sign in again.'
          : 'User updated successfully.';
        this.editUser = null;

        if (this.user && this.user.id === updated.id) {
          this.user = {
            ...this.user,
            name: updated.name,
            email: updated.email
          };
        }

        this.loadUsers();
      },
      error: (error) => {
        this.saving = false;
        this.editError = this.apiErrorMessage(
          error,
          'Unable to update this user.'
        );
      }
    });
  }

  toggleBlock(user: AdminUser): void {
    if (this.isSelf(user) || this.actionUserId !== null) {
      return;
    }

    this.actionUserId = user.id;
    this.actionError = '';
    this.successMessage = '';

    const request = user.is_blocked
      ? this.auth.unblockAdminUser(user.id)
      : this.auth.blockAdminUser(user.id);

    request.subscribe({
      next: () => {
        this.actionUserId = null;
        this.successMessage = user.is_blocked
          ? 'User unblocked successfully.'
          : 'User blocked successfully. Existing sessions can no longer access protected endpoints.';
        this.loadUsers();
      },
      error: (error) => {
        this.actionUserId = null;
        this.actionError = this.apiErrorMessage(
          error,
          'Unable to change this account status.'
        );
      }
    });
  }

  askDelete(user: AdminUser): void {
    if (this.isSelf(user)) {
      return;
    }

    this.deleteUser = user;
    this.deleteError = '';
    this.successMessage = '';
  }

  cancelDelete(): void {
    this.deleteUser = null;
    this.deleteError = '';
    this.deleting = false;
  }

  confirmDelete(): void {
    if (!this.deleteUser || this.deleting) {
      return;
    }

    const target = this.deleteUser;
    this.deleting = true;
    this.deleteError = '';

    this.auth.deleteAdminUser(target.id).subscribe({
      next: (response) => {
        this.deleting = false;
        this.deleteUser = null;
        this.successMessage =
          response.message || 'User deleted successfully.';

        if (this.detailsUser && this.detailsUser.id === target.id) {
          this.closeDetails();
        }

        if (this.users.length === 1 && this.page > 1) {
          this.page -= 1;
        }

        this.loadUsers();
      },
      error: (error) => {
        this.deleting = false;
        this.deleteError = this.apiErrorMessage(
          error,
          'Unable to delete this user.'
        );
      }
    });
  }

  viewUser(user: AdminUser): void {
    this.detailsUser = user;
    this.loginHistory = null;
    this.historyError = '';
    this.historyLoading = true;

    this.auth.getAdminUserLogins(user.id, { pageSize: 20 }).subscribe({
      next: (history) => {
        this.loginHistory = history;
        this.historyLoading = false;
      },
      error: (error) => {
        this.historyLoading = false;
        this.historyError = this.apiErrorMessage(
          error,
          'Unable to load login history.'
        );
      }
    });
  }

  closeDetails(): void {
    this.detailsUser = null;
    this.loginHistory = null;
    this.historyError = '';
    this.historyLoading = false;
  }

  statusLabel(status: AdminUserStatus): string {
    if (status === 'active') {
      return 'Active';
    }

    if (status === 'blocked') {
      return 'Blocked';
    }

    return 'Inactive';
  }

  statusClasses(status: AdminUserStatus): string {
    if (status === 'active') {
      return 'border-emerald-400/20 bg-emerald-400/[0.08] text-emerald-300';
    }

    if (status === 'blocked') {
      return 'border-rose-400/20 bg-rose-400/[0.08] text-rose-300';
    }

    return 'border-amber-400/20 bg-amber-400/[0.08] text-amber-300';
  }

  roleClasses(role: 'admin' | 'user'): string {
    return role === 'admin'
      ? 'border-amber-300/20 bg-amber-300/[0.08] text-amber-300'
      : 'border-blue-300/20 bg-blue-400/[0.08] text-blue-300';
  }

  providerLabel(provider: string): string {
    if (provider === 'password') {
      return 'Email & password';
    }

    if (provider === 'google') {
      return 'Google';
    }

    if (provider === 'google+password') {
      return 'Google + password';
    }

    return 'Unknown';
  }

  methodLabel(method: string | null): string {
    if (method === 'password') {
      return 'Password';
    }

    if (method === 'google') {
      return 'Google';
    }

    return 'Not available';
  }

  logout(): void {
    this.auth.logout();
    void this.router.navigate(['/auth']);
  }

  private apiErrorMessage(error: unknown, fallback: string): string {
    const httpError = error as {
      status?: number;
      error?: { detail?: unknown };
    };

    if (httpError.status === 401) {
      this.auth.clearSession();
      void this.router.navigate(['/auth']);
      return 'Your session has expired. Please sign in again.';
    }

    if (httpError.status === 403) {
      void this.router.navigate(['/dashboard']);
      return 'Administrator access is required.';
    }

    if (typeof httpError.error?.detail === 'string') {
      return httpError.error.detail;
    }

    return fallback;
  }
}
