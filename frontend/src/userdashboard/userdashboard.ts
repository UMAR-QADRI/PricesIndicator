import { CommonModule } from '@angular/common';
import { Component, HostListener, OnDestroy, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import {
  AuthServ,
  AuthUser,
  ScraperInfo,
  ScraperProduct
} from '../auth-serv';

interface ScraperResultGroup {
  scraper: ScraperInfo;
  products: ScraperProduct[];
}

interface ScraperErrorGroup {
  scraper: ScraperInfo;
  message: string;
}

interface DetailEntry {
  key: string;
  label: string;
  kind: 'text' | 'url' | 'image' | 'list' | 'json';
  value: unknown;
}

interface DetailSection {
  id: string;
  title: string;
  entries: DetailEntry[];
}

@Component({
  selector: 'app-user-dashboard',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterLink],
  templateUrl: './userdashboard.html'
})
export class UserDashboard implements OnInit, OnDestroy {
  user: AuthUser | null = null;
  loading = true;
  errorMessage = '';

  scrapers: ScraperInfo[] = [];
  scrapersLoading = false;
  scrapersError = '';
  selectedScraperIds: string[] = [];

  keyword = '';
  lastKeyword = '';
  searching = false;
  hasSearched = false;
  searchError = '';
  resultGroups: ScraperResultGroup[] = [];
  errorGroups: ScraperErrorGroup[] = [];
  selectedProduct: ScraperProduct | null = null;
  selectedScraperName = '';
  selectedProductSections: DetailSection[] = [];
  private bodyOverflowBeforeModal = '';

  constructor(
    private auth: AuthServ,
    private router: Router
  ) {}

  ngOnInit(): void {
    this.loadAccount();
  }

  ngOnDestroy(): void {
    this.restoreBodyScroll();
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.selectedProduct) {
      this.clearSelectedProduct();
    }
  }

  loadAccount(): void {
    this.loading = true;
    this.errorMessage = '';

    this.auth.getMe().subscribe({
      next: (user) => {
        if (user.role === 'admin') {
          void this.router.navigate(['/admin']);
          return;
        }

        this.user = user;
        this.loading = false;
        this.loadScrapers();
      },
      error: (error) => {
        this.loading = false;

        if (error.status === 401) {
          this.auth.clearSession();
          void this.router.navigate(['/auth']);
          return;
        }

        this.errorMessage =
          'Unable to load your account right now. Please try again.';
      }
    });
  }

  loadScrapers(): void {
    this.scrapersLoading = true;
    this.scrapersError = '';

    this.auth.getScrapers().subscribe({
      next: (response) => {
        this.scrapers = response.scrapers.filter(
          (scraper) => scraper.enabled
        );
        this.selectedScraperIds = this.scrapers.map((scraper) => scraper.id);
        this.scrapersLoading = false;
      },
      error: (error) => {
        this.scrapersLoading = false;
        this.scrapers = [];
        this.selectedScraperIds = [];
        this.scrapersError = this.apiErrorMessage(
          error,
          'Unable to load the available scrapers.'
        );
      }
    });
  }

  toggleScraper(scraperId: string, event: Event): void {
    const checked = (event.target as HTMLInputElement).checked;

    if (checked && !this.selectedScraperIds.includes(scraperId)) {
      this.selectedScraperIds = [...this.selectedScraperIds, scraperId];
      return;
    }

    if (!checked) {
      this.selectedScraperIds = this.selectedScraperIds.filter(
        (id) => id !== scraperId
      );
    }
  }

  isScraperSelected(scraperId: string): boolean {
    return this.selectedScraperIds.includes(scraperId);
  }

  search(): void {
    if (this.searching) {
      return;
    }

    const keyword = this.keyword.trim();
    this.searchError = '';

    if (!keyword) {
      this.searchError = 'Enter a product keyword.';
      return;
    }

    if (this.selectedScraperIds.length === 0) {
      this.searchError = 'Select at least one scraper.';
      return;
    }

    this.searching = true;
    this.hasSearched = true;
    this.lastKeyword = keyword;
    this.resultGroups = [];
    this.errorGroups = [];
    this.clearSelectedProduct();

    this.auth.searchScrapers(keyword, this.selectedScraperIds).subscribe({
      next: (response) => {
        const selectedScrapers = this.selectedScraperIds
          .map((id) => this.scrapers.find((scraper) => scraper.id === id))
          .filter((scraper): scraper is ScraperInfo => Boolean(scraper));

        this.resultGroups = selectedScrapers
          .map((scraper) => ({
            scraper,
            products: response.results?.[scraper.id] ?? []
          }))
          .filter((group) => group.products.length > 0);

        this.errorGroups = selectedScrapers
          .filter((scraper) => Boolean(response.errors?.[scraper.id]))
          .map((scraper) => ({
            scraper,
            message:
              response.errors?.[scraper.id] ?? 'The scraper failed.'
          }));

        this.searching = false;
      },
      error: (error) => {
        this.searching = false;
        this.searchError = this.apiErrorMessage(
          error,
          'Unable to search the selected scrapers. Please try again.'
        );
      }
    });
  }

  get totalProducts(): number {
    return this.resultGroups.reduce(
      (total, group) => total + group.products.length,
      0
    );
  }

  selectProduct(product: ScraperProduct, scraperName: string): void {
    this.selectedProduct = product;
    this.selectedScraperName = product.platform?.toString() || scraperName;
    this.selectedProductSections = this.buildDetailSections(product);
    this.lockBodyScroll();
  }

  clearSelectedProduct(): void {
    this.selectedProduct = null;
    this.selectedScraperName = '';
    this.selectedProductSections = [];
    this.restoreBodyScroll();
  }

  closeDetailsOnBackdrop(event: MouseEvent): void {
    if (event.target === event.currentTarget) {
      this.clearSelectedProduct();
    }
  }

  get detailImage(): string {
    return this.selectedProduct ? this.productImage(this.selectedProduct) : '';
  }

  isSelectedProduct(product: ScraperProduct): boolean {
    return this.selectedProduct === product;
  }

  productTitle(product: ScraperProduct): string {
    const raw = product.title ?? product['name'];
    return typeof raw === 'string' && raw.trim() ? raw.trim() : 'Product name unavailable';
  }

  productImage(product: ScraperProduct): string {
    if (typeof product.image === 'string' && product.image) {
      return product.image;
    }
    if (Array.isArray(product.images)) {
      const first = product.images.find((value) => typeof value === 'string' && value);
      return typeof first === 'string' ? first : '';
    }
    return '';
  }

  productUrl(product: ScraperProduct): string {
    const url = product.product_url || product.url;
    return typeof url === 'string' ? url : '';
  }

  productPrice(product: ScraperProduct): string {
    if (!this.hasValue(product.price)) {
      return '';
    }
    return `${product.currency ?? ''} ${product.price}`.trim();
  }

  productOriginalPrice(product: ScraperProduct): string {
    if (!this.hasValue(product.original_price)) {
      return '';
    }
    return `${product.currency ?? ''} ${product.original_price}`.trim();
  }

  hasOriginalPrice(product: ScraperProduct): boolean {
    if (!this.hasValue(product.original_price)) {
      return false;
    }
    if (!this.hasValue(product.price)) {
      return true;
    }
    return String(product.original_price) !== String(product.price);
  }

  reviewCount(product: ScraperProduct): string | number | null {
    const value = product.review_count ?? product.rating_count;
    return typeof value === 'string' || typeof value === 'number' ? value : null;
  }

  hasValue(value: unknown): boolean {
    if (value === null || value === undefined) {
      return false;
    }
    if (typeof value === 'string') {
      return value.trim() !== '';
    }
    if (Array.isArray(value)) {
      return value.length > 0;
    }
    if (typeof value === 'object') {
      return Object.keys(value as Record<string, unknown>).length > 0;
    }
    return true;
  }

  isImageUrl(value: unknown): value is string {
    return typeof value === 'string' && /^https?:\/\/.+/i.test(value) &&
      /\.(png|jpe?g|webp|gif|avif|svg)(\?.*)?$/i.test(value);
  }

  asText(value: unknown): string {
    if (value === null || value === undefined) {
      return '';
    }
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      return String(value);
    }
    try {
      return JSON.stringify(value, null, 2);
    } catch {
      return String(value);
    }
  }

  asArray(value: unknown): unknown[] {
    return Array.isArray(value) ? value : [];
  }

  isRecord(value: unknown): value is Record<string, unknown> {
    return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
  }

  isSimpleValue(value: unknown): boolean {
    return !this.isImageUrl(value) && !this.isRecord(value);
  }

  objectEntries(value: unknown): Array<{ key: string; value: unknown }> {
    if (!this.isRecord(value)) {
      return [];
    }
    return Object.entries(value)
      .filter(([, entryValue]) => this.hasValue(entryValue))
      .map(([key, entryValue]) => ({
        key,
        value: entryValue
      }));
  }

  isOverviewKey(key: string): boolean {
    return ['title', 'name', 'price', 'original_price', 'discount', 'currency', 'platform', 'website', 'source', 'store', 'availability', 'stock', 'product_url', 'url', 'link', 'image', 'images'].includes(key);
  }

  private buildDetailSections(product: ScraperProduct): DetailSection[] {
    const entries = this.buildDetailEntries(product).filter((entry) => !this.isOverviewKey(entry.key));
    const sellerKeys = new Set(['seller', 'seller_name', 'seller_rating', 'seller_info', 'seller_information', 'vendor', 'shop', 'merchant']);
    const reviewKeys = new Set(['rating', 'review_count', 'rating_count', 'reviews', 'review_details', 'review', 'customer_reviews']);
    const productKeys = new Set(['description', 'specifications', 'specs', 'features', 'highlights', 'brand', 'category', 'model', 'sku', 'product_details']);

    const sections: DetailSection[] = [
      { id: 'seller', title: 'Seller information', entries: [] },
      { id: 'product', title: 'Product information', entries: [] },
      { id: 'reviews', title: 'Ratings and reviews', entries: [] },
      { id: 'additional', title: 'Additional details', entries: [] }
    ];

    for (const entry of entries) {
      const key = entry.key.toLowerCase();
      if (sellerKeys.has(key) || key.includes('seller') || key.includes('vendor') || key.includes('merchant')) {
        sections[0].entries.push(entry);
      } else if (reviewKeys.has(key) || key.includes('review') || key === 'rating' || key.includes('rating')) {
        sections[2].entries.push(entry);
      } else if (productKeys.has(key) || key.includes('description') || key.includes('spec') || key.includes('feature')) {
        sections[1].entries.push(entry);
      } else {
        sections[3].entries.push(entry);
      }
    }

    return sections.filter((section) => section.entries.length > 0);
  }

  private buildDetailEntries(product: ScraperProduct): DetailEntry[] {
    const preferred = [
      'title', 'name', 'price', 'original_price', 'discount', 'currency',
      'platform', 'website', 'source', 'seller', 'seller_name', 'seller_rating', 'seller_info',
      'rating', 'review_count', 'rating_count', 'availability', 'stock',
      'brand', 'category', 'model', 'sku', 'product_url', 'url', 'image', 'images',
      'description', 'specifications', 'features', 'highlights', 'reviews', 'review_details'
    ];

    const keys = [
      ...preferred.filter((key) => key in product),
      ...Object.keys(product).filter((key) => !preferred.includes(key))
    ];

    return keys
      .filter((key) => this.hasValue(product[key]))
      .map((key) => ({
        key,
        label: this.labelForKey(key),
        kind: this.valueKind(key, product[key]),
        value: product[key]
      }));
  }

  private lockBodyScroll(): void {
    if (typeof document === 'undefined' || document.body.style.overflow === 'hidden') {
      return;
    }
    this.bodyOverflowBeforeModal = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }

  private restoreBodyScroll(): void {
    if (typeof document === 'undefined') {
      return;
    }
    document.body.style.overflow = this.bodyOverflowBeforeModal;
  }

  private labelForKey(key: string): string {
    return key
      .replace(/_/g, ' ')
      .replace(/([a-z])([A-Z])/g, '$1 $2')
      .replace(/\b\w/g, (char) => char.toUpperCase());
  }

  private valueKind(key: string, value: unknown): DetailEntry['kind'] {
    if (key.includes('url') || key === 'link') {
      return 'url';
    }
    if (key.includes('image')) {
      return Array.isArray(value) ? 'list' : 'image';
    }
    if (Array.isArray(value)) {
      return 'list';
    }
    if (value && typeof value === 'object') {
      return 'json';
    }
    if (typeof value === 'string' && /^https?:\/\//i.test(value)) {
      return this.isImageUrl(value) ? 'image' : 'url';
    }
    return 'text';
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

    if (httpError.status === 401 || httpError.status === 403) {
      this.auth.clearSession();
      void this.router.navigate(['/auth']);
      return 'Your session has expired. Please sign in again.';
    }

    if (typeof httpError.error?.detail === 'string') {
      return httpError.error.detail;
    }

    if (Array.isArray(httpError.error?.detail)) {
      const first = httpError.error.detail[0] as { msg?: unknown } | undefined;

      if (typeof first?.msg === 'string') {
        return first.msg;
      }
    }

    return fallback;
  }
}
