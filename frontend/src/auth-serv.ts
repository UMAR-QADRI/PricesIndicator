import { Injectable } from '@angular/core';
import {
  HttpClient,
  HttpHeaders,
  HttpParams
} from '@angular/common/http';
import { Observable } from 'rxjs';

export interface AuthResponse {
  message?: string;
  challenge_id?: string;
  resend_after_seconds?: number;
  reset_token?: string;
  expires_in_seconds?: number;
  access_token?: string;
  token_type?: string;
  user?: AuthUser;
}

export interface AuthUser {
  id: number;
  name: string;
  email: string;
  role: 'admin' | 'user';
  email_verified: boolean;
}

export type AdminUserStatus = 'active' | 'blocked' | 'inactive';

export interface AdminUser {
  id: number;
  name: string;
  email: string;
  role: 'admin' | 'user';
  email_verified: boolean;
  status: AdminUserStatus;
  is_blocked: boolean;
  auth_provider: string;
  created_at: string;
  last_login_at: string | null;
  last_login_method: string | null;
}

export interface AdminUserPage {
  items: AdminUser[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface AdminLoginEvent {
  id: number;
  method: string;
  logged_in_at: string;
}

export interface AdminLoginHistory {
  items: AdminLoginEvent[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  last_login_at: string | null;
  last_login_method: string | null;
}

export interface AdminUserUpdate {
  name?: string;
  email?: string;
  role?: 'admin' | 'user';
}

export interface ScraperInfo {
  product_limit?: number;
  id: string;
  name: string;
  enabled: boolean;
  available: boolean;
  cache_days: number;
}

export interface ProductPriceHistoryEntry {
  old_price: number | null;
  new_price: number | null;
  currency: string | null;
  scraper_name: string | null;
  recorded_at: string | null;
}

export interface Listing {
  id: number;
  title: string;
  price: number | null;
  currency: string | null;
  source: string;
  url: string | null;
  stock: string | null;
  updated: string | null;
  issues: string[];
}

export interface ScraperProduct {
  keyword_match?: boolean;
  variant_details?: string;
  match_status?: string;
  equivalence_group?: string | null;
  comparison_price?: number | null;
  id?: number | null;
  identity_key?: string | null;
  previous_price?: number | null;
  price_change?: number | null;
  price_change_percent?: number | null;
  price_history?: ProductPriceHistoryEntry[];
  title?: string | null;
  price?: string | number | null;
  original_price?: string | number | null;
  discount?: string | null;
  currency?: string | null;
  image?: string | null;
  images?: string[] | null;
  product_url?: string | null;
  url?: string | null;
  rating?: string | number | null;
  review_count?: string | number | null;
  rating_count?: string | number | null;
  seller?: string | null;
  platform?: string | null;
  brand?: string | null;
  availability?: string | null;
  [key: string]: unknown;
}

export interface ScraperSearchPersistence {
  status: string;
  saved: number;
  verified: number;
  failed: Array<{ title: string | null; identity_key: string | null; error: string }>;
}

export interface ScraperMarketplace {
  id: string;
  name: string;
}

export interface ScraperCoverageEntry {
  status?: string;
  fresh?: boolean;
  searched_now?: boolean;
}

export interface ScraperSearchResponse {
  keyword: string;
  category?: string;
  category_label?: string;
  category_source?: string;
  marketplaces?: ScraperMarketplace[];
  results: Record<string, ScraperProduct[]>;
  errors: Record<string, string>;
  statuses?: Record<string, string>;
  raw_counts?: Record<string, number>;
  valid_counts?: Record<string, number>;
  durations?: Record<string, number>;
  coverage?: Record<string, ScraperCoverageEntry>;
  missing_scrapers?: string[];
  source?: string;
  persistence?: ScraperSearchPersistence;
  message?: string;
}

export interface WishlistItem {
  id: number;
  item_key: string;
  product_key: string;
  title: string;
  product_url: string | null;
  image: string | null;
  platform: string | null;
  price_text: string | null;
  product_data: ScraperProduct;
  created_at: string | null;
}

export interface AdminOverview {
  users: {
    total: number;
    verified: number;
    blocked: number;
  };
  scrapers: {
    total: number;
    active: number;
    inactive: number;
  };
  analytics: AdminAnalyticsTotals;
}

export interface AdminAnalyticsTotals {
  total_searches: number;
  cache_hits: number;
  total_executions: number;
  successful_executions: number;
  failed_executions: number;
  empty_executions: number;
  total_users: number;
  most_used_scraper: {
    id: string;
    name: string;
    count: number;
  } | null;
  least_used_scraper: {
    id: string;
    name: string;
    count: number;
  } | null;
  most_searched_keyword: {
    keyword: string;
    count: number;
  } | null;
}

export interface AdminScraperAnalytics {
  id: string;
  name: string;
  enabled: boolean;
  available: boolean;
  cache_days: number;
  execution_count: number;
  success_count: number;
  failed_count: number;
  empty_count: number;
  success_rate: number;
  last_success_at: string | null;
}

export interface AdminAnalytics {
  days: number | null;
  totals: AdminAnalyticsTotals;
  scrapers: AdminScraperAnalytics[];
  top_keywords: Array<{ keyword: string; count: number }>;
  distribution: Array<{
    id: string;
    name: string;
    count: number;
    percentage: number;
  }>;
  activity: Array<{ date: string; count: number }>;
}

@Injectable({
  providedIn: 'root'
})
export class AuthServ {
  listings(title: string, source: string, offset: number) {
    return this.http.get<{items: Listing[], more: boolean}>(this.apiUrl + '/api/admin/listings', {
      headers: this.getAuthHeaders(), params: {title, source, offset}
    });
  }

  removeListing(id: number) {
    return this.http.delete<void>(this.apiUrl + '/api/admin/listings/' + id, {headers: this.getAuthHeaders()});
  }

  private readonly apiUrl = 'http://localhost:8000';

  constructor(private http: HttpClient) {}

  signup(data: {
    name: string;
    email: string;
    password: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/signup`,
      data
    );
  }

  login(data: {
    email: string;
    password: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/login`,
      data
    );
  }

  verifyOTP(data: {
    challenge_id: string;
    otp: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/verify-otp`,
      data
    );
  }

  resendOTP(data: {
    challenge_id: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/resend-otp`,
      data
    );
  }

  forgotPassword(data: {
    email: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/forgot-password`,
      data
    );
  }

  resendResetOTP(data: {
    challenge_id: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/resend-password-reset`,
      data
    );
  }

  verifyResetOTP(data: {
    challenge_id: string;
    otp: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/verify-password-reset-otp`,
      data
    );
  }

  resetPassword(data: {
    reset_token: string;
    password: string;
  }): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/reset-password`,
      data
    );
  }

  googleLogin(idToken: string): Observable<AuthResponse> {
    return this.http.post<AuthResponse>(
      `${this.apiUrl}/auth/google`,
      { id_token: idToken }
    );
  }

  getMe(): Observable<AuthUser> {
    return this.http.get<AuthUser>(
      `${this.apiUrl}/auth/me`,
      { headers: this.getAuthHeaders() }
    );
  }

  checkAdminAccess(): Observable<{
    message: string;
    user: AuthUser;
  }> {
    return this.http.get<{
      message: string;
      user: AuthUser;
    }>(
      `${this.apiUrl}/admin/check`,
      { headers: this.getAuthHeaders() }
    );
  }

  getAdminUsers(options: {
    search?: string;
    status?: AdminUserStatus | 'all';
    page?: number;
    pageSize?: number;
  } = {}): Observable<AdminUserPage> {
    let params = new HttpParams()
      .set('page', String(options.page ?? 1))
      .set('page_size', String(options.pageSize ?? 10))
      .set('status', options.status ?? 'all');

    const search = options.search?.trim();

    if (search) {
      params = params.set('search', search);
    }

    return this.http.get<AdminUserPage>(
      `${this.apiUrl}/admin/users`,
      {
        headers: this.getAuthHeaders(),
        params
      }
    );
  }

  getAdminUser(userId: number): Observable<AdminUser> {
    return this.http.get<AdminUser>(
      `${this.apiUrl}/admin/users/${userId}`,
      { headers: this.getAuthHeaders() }
    );
  }

  getAdminUserLogins(
    userId: number,
    options: { page?: number; pageSize?: number } = {}
  ): Observable<AdminLoginHistory> {
    const params = new HttpParams()
      .set('page', String(options.page ?? 1))
      .set('page_size', String(options.pageSize ?? 20));

    return this.http.get<AdminLoginHistory>(
      `${this.apiUrl}/admin/users/${userId}/logins`,
      {
        headers: this.getAuthHeaders(),
        params
      }
    );
  }

  updateAdminUser(
    userId: number,
    data: AdminUserUpdate
  ): Observable<AdminUser> {
    return this.http.patch<AdminUser>(
      `${this.apiUrl}/admin/users/${userId}`,
      data,
      { headers: this.getAuthHeaders() }
    );
  }

  blockAdminUser(userId: number): Observable<AdminUser> {
    return this.http.post<AdminUser>(
      `${this.apiUrl}/admin/users/${userId}/block`,
      {},
      { headers: this.getAuthHeaders() }
    );
  }

  unblockAdminUser(userId: number): Observable<AdminUser> {
    return this.http.post<AdminUser>(
      `${this.apiUrl}/admin/users/${userId}/unblock`,
      {},
      { headers: this.getAuthHeaders() }
    );
  }

  deleteAdminUser(userId: number): Observable<{
    message: string;
    user_id: number;
  }> {
    return this.http.delete<{
      message: string;
      user_id: number;
    }>(
      `${this.apiUrl}/admin/users/${userId}`,
      { headers: this.getAuthHeaders() }
    );
  }

  getAdminOverview(): Observable<AdminOverview> {
    return this.http.get<AdminOverview>(
      `${this.apiUrl}/admin/overview`,
      { headers: this.getAuthHeaders() }
    );
  }

  getAdminAnalytics(days = 30): Observable<AdminAnalytics> {
    return this.http.get<AdminAnalytics>(
      `${this.apiUrl}/admin/analytics`,
      {
        headers: this.getAuthHeaders(),
        params: { days: String(days) }
      }
    );
  }

  getScrapers(): Observable<{ scrapers: ScraperInfo[] }> {
    return this.http.get<{ scrapers: ScraperInfo[] }>(
      `${this.apiUrl}/api/scrapers`,
      { headers: this.getAuthHeaders() }
    );
  }

  getWishlist(): Observable<{ items: WishlistItem[] }> {
    return this.http.get<{ items: WishlistItem[] }>(
      `${this.apiUrl}/api/wishlist`,
      { headers: this.getAuthHeaders() }
    );
  }

  addWishlistItem(data: {
    product_key: string;
    title: string;
    product_url?: string | null;
    image?: string | null;
    platform?: string | null;
    price_text?: string | null;
    product_data?: ScraperProduct;
  }): Observable<WishlistItem> {
    return this.http.post<WishlistItem>(
      `${this.apiUrl}/api/wishlist`,
      data,
      { headers: this.getAuthHeaders() }
    );
  }

  removeWishlistItem(itemId: number): Observable<void> {
    return this.http.delete<void>(
      `${this.apiUrl}/api/wishlist/${itemId}`,
      { headers: this.getAuthHeaders() }
    );
  }

  searchScrapers(
    keyword: string,
    scrapers: string[],
    category = 'auto',
    limit = 10
  ): Observable<ScraperSearchResponse> {
    return this.http.post<ScraperSearchResponse>(
      `${this.apiUrl}/api/scrapers/search`,
      { keyword, scrapers, category, limit },
      { headers: this.getAuthHeaders() }
    );
  }

  updateScraperSettings(
    scraperId: string,
    data: { enabled?: boolean; cache_days?: number; product_limit?: number }
  ): Observable<ScraperInfo> {
    return this.http.patch<ScraperInfo>(
      `${this.apiUrl}/api/admin/scrapers/${scraperId}`,
      data,
      { headers: this.getAuthHeaders() }
    );
  }

  updateScraperStatus(
    scraperId: string,
    enabled: boolean
  ): Observable<ScraperInfo> {
    return this.updateScraperSettings(scraperId, { enabled });
  }

  getUserId(): number | null {
    const raw = localStorage.getItem('user_id');
    if (!raw) {
      return null;
    }
    const id = Number(raw);
    return Number.isFinite(id) ? id : null;
  }

  saveUser(user: AuthUser): void {
    localStorage.setItem('user_id', String(user.id));
  }

  wishlistStorageKey(): string | null {
    const id = this.getUserId();
    return id ? `prices_indicator_wishlist_${id}` : null;
  }

  readLocalWishlist<T = unknown>(): T[] {
    const key = this.wishlistStorageKey();
    if (!key) {
      return [];
    }
    try {
      const raw = localStorage.getItem(key);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? (parsed as T[]) : [];
    } catch {
      return [];
    }
  }

  writeLocalWishlist(items: unknown[]): void {
    const key = this.wishlistStorageKey();
    if (!key) {
      return;
    }
    try {
      localStorage.setItem(key, JSON.stringify(items));
    } catch {
      // Storage failures are non-fatal; database remains authoritative.
    }
  }

  clearLocalWishlist(): void {
    const key = this.wishlistStorageKey();
    if (key) {
      localStorage.removeItem(key);
    }
  }

  savetoken(token: string): void {
    localStorage.setItem('access_token', token);
  }

  getToken(): string | null {
    return localStorage.getItem('access_token');
  }

  getAuthHeaders(): HttpHeaders {
    const token = this.getToken();

    return new HttpHeaders({
      Authorization: `Bearer ${token ?? ''}`
    });
  }

  clearOtpSession(): void {
    sessionStorage.removeItem('otp_challenge_id');
    sessionStorage.removeItem('otp_email');
    sessionStorage.removeItem('otp_resend_available_at');
  }

  clearPasswordResetSession(): void {
    sessionStorage.removeItem('reset_challenge_id');
    sessionStorage.removeItem('reset_email');
    sessionStorage.removeItem('reset_resend_available_at');
  }

  clearSession(): void {
    localStorage.removeItem('access_token');
    localStorage.removeItem('user_id');
    this.clearOtpSession();
    this.clearPasswordResetSession();
  }

  logout(): void {
    this.clearSession();
  }
}