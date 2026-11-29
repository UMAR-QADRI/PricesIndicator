import { CommonModule } from '@angular/common';
import { Component, HostListener, OnDestroy, OnInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import {
  AuthServ,
  AuthUser,
  ScraperInfo,
  ScraperMarketplace,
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

interface NormalizedReview {
  author: string;
  rating: number | null;
  title: string;
  text: string;
  date: string;
  images: string[];
}

interface DetailEntry {
  key: string;
  label: string;
  kind: 'text' | 'url' | 'image' | 'list';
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
  category = 'auto';
  categoryOptions = [
    { value: 'auto', label: 'Auto Detect' },
    { value: 'mobiles', label: 'Mobiles' },
    { value: 'laptops', label: 'Laptops' },
    { value: 'electronics', label: 'Electronics' },
    { value: 'home_appliances', label: 'Home Appliances' },
    { value: 'groceries', label: 'Groceries' },
    { value: 'beauty_personal_care', label: 'Beauty & Personal Care' },
    { value: 'general', label: 'General / Other' }
  ];
  lastKeyword = '';
  lastCategoryLabel = '';
  searchedMarketplaces: ScraperMarketplace[] = [];
  searching = false;
  hasSearched = false;
  searchError = '';
  resultGroups: ScraperResultGroup[] = [];
  emptyScrapers: ScraperInfo[] = [];
  errorGroups: ScraperErrorGroup[] = [];
  scraperStatuses: Record<string, string> = {};
  scraperDurations: Record<string, number> = {};
  selectedProduct: ScraperProduct | null = null;
  selectedScraperName = '';
  selectedProductSections: DetailSection[] = [];
  selectedReviews: NormalizedReview[] = [];
  reviewGalleryIndex: Record<number, number> = {};
  lightboxImage = '';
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
    if (this.lightboxImage) {
      this.closeLightbox();
      return;
    }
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
    this.lastCategoryLabel = this.categoryOptions.find(
      (option) => option.value === this.category
    )?.label ?? 'Auto Detect';
    this.resultGroups = [];
    this.emptyScrapers = [];
    this.errorGroups = [];
    this.scraperStatuses = {};
    this.scraperDurations = {};
    this.searchedMarketplaces = [];
    this.clearSelectedProduct();

    this.auth.searchScrapers(keyword, this.selectedScraperIds, this.category).subscribe({
      next: (response) => {
        const selectedScrapers = this.selectedScraperIds
          .map((id) => this.scrapers.find((scraper) => scraper.id === id))
          .filter((scraper): scraper is ScraperInfo => Boolean(scraper));
        const marketplaces: ScraperInfo[] = response.marketplaces?.length
          ? response.marketplaces.map((marketplace) => ({
              id: marketplace.id,
              name: marketplace.name,
              enabled: true,
              available: true
            }))
          : selectedScrapers;

        this.searchedMarketplaces = response.marketplaces ?? [];
        this.lastCategoryLabel = response.category_label ?? this.lastCategoryLabel;
        this.scraperStatuses = { ...(response.statuses ?? {}) };
        this.scraperDurations = { ...(response.durations ?? {}) };
        this.resultGroups = marketplaces
          .map((scraper) => ({
            scraper,
            products: response.results?.[scraper.id] ?? []
          }))
          .filter((group) => group.products.length > 0);

        this.errorGroups = [];
        this.emptyScrapers = [];

        for (const scraper of marketplaces) {
          const status = this.scraperStatuses[scraper.id] ?? '';
          const products = response.results?.[scraper.id] ?? [];
          const error = response.errors?.[scraper.id] ?? '';
          const failed = this.isFailedStatus(status);

          if (failed || (error && status !== 'partial')) {
            this.errorGroups.push({
              scraper,
              message: error || this.statusMessage(status)
            });
            continue;
          }

          if (error && status === 'partial') {
            this.errorGroups.push({ scraper, message: error });
          }

          if (products.length === 0) {
            this.emptyScrapers.push(scraper);
          }
        }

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

  durationLabel(seconds: number | undefined): string {
    if (seconds === undefined || !Number.isFinite(seconds)) {
      return '';
    }
    if (seconds < 1) {
      return `${Math.round(seconds * 1000)}ms`;
    }
    return `${seconds.toFixed(1)}s`;
  }

  isFailedStatus(status: string): boolean {
    return ['timeout', 'error', 'disabled', 'unavailable'].includes(status);
  }

  statusMessage(status: string): string {
    const messages: Record<string, string> = {
      timeout: 'This marketplace took too long to respond.',
      error: 'This marketplace failed to complete the search.',
      disabled: 'This marketplace is disabled by the administrator.',
      unavailable: 'This marketplace is currently unavailable.'
    };
    return messages[status] ?? 'This marketplace could not complete the search.';
  }

  statusLabel(status: string): string {
    const labels: Record<string, string> = {
      success: 'Success',
      partial: 'Partial results',
      empty: 'No matches',
      timeout: 'Timed out',
      error: 'Error',
      disabled: 'Disabled',
      unavailable: 'Unavailable',
      database: 'Saved results'
    };
    return labels[status] ?? status;
  }

  selectProduct(product: ScraperProduct, scraperName: string): void {
    this.selectedProduct = product;
    this.selectedScraperName = product.platform?.toString() || scraperName;
    this.selectedProductSections = this.buildDetailSections(product);
    this.selectedReviews = this.normalizeReviews(
      product['reviews'] ?? product['review_details'] ?? product['customer_reviews']
    );
    this.reviewGalleryIndex = {};
    this.lightboxImage = '';
    this.lockBodyScroll();
  }

  clearSelectedProduct(): void {
    this.selectedProduct = null;
    this.selectedScraperName = '';
    this.selectedProductSections = [];
    this.selectedReviews = [];
    this.reviewGalleryIndex = {};
    this.lightboxImage = '';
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

  safeImageUrl(value: unknown): string | null {
    if (typeof value !== 'string') {
      return null;
    }
    const text = value.trim();
    if (!text) {
      return null;
    }
    if (/^data:image\/(png|jpeg|jpg|gif|webp|avif|svg\+xml);/i.test(text)) {
      return text.length > 500000 ? null : text;
    }
    const candidate = text.startsWith('//') ? `https:${text}` : text;
    try {
      const url = new URL(candidate);
      const lower = url.href.toLowerCase();
      if (
        (url.protocol === 'http:' || url.protocol === 'https:') &&
        (/\.(png|jpe?g|webp|gif|avif|svg)(?:[?#]|$)/.test(lower) ||
          lower.includes('/image') ||
          lower.includes('image='))
      ) {
        return url.href;
      }
    } catch {
      return null;
    }
    return null;
  }

  isImageUrl(value: unknown): value is string {
    return this.safeImageUrl(value) !== null;
  }

  asText(value: unknown): string {
    if (value === null || value === undefined) {
      return '';
    }
    if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
      return String(value);
    }
    if (Array.isArray(value)) {
      return value
        .map((item) => this.asText(item))
        .filter((item) => item)
        .join(', ');
    }
    if (this.isRecord(value)) {
      return Object.values(value)
        .map((item) => this.asText(item))
        .filter((item) => item)
        .join(' · ');
    }
    return '';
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

  private readText(record: Record<string, unknown>, keys: string[]): string {
    for (const key of keys) {
      const value = record[key];
      if (typeof value === 'string' && value.trim()) {
        return value.trim();
      }
      if (typeof value === 'number') {
        return String(value);
      }
    }
    return '';
  }

  private collectImages(value: unknown): string[] {
    const images: string[] = [];
    const seen = new Set<string>();
    const walk = (item: unknown): void => {
      const url = this.safeImageUrl(item);
      if (url) {
        if (!seen.has(url)) {
          seen.add(url);
          images.push(url);
        }
        return;
      }
      if (Array.isArray(item)) {
        item.forEach(walk);
        return;
      }
      if (this.isRecord(item)) {
        Object.values(item).forEach(walk);
      }
    };
    walk(value);
    return images;
  }

  normalizeReviews(value: unknown): NormalizedReview[] {
    let raw: unknown[] = [];
    if (Array.isArray(value)) {
      raw = value;
    } else if (this.isRecord(value)) {
      const nested =
        value['reviews'] ?? value['review_details'] ?? value['customer_reviews'];
      raw = Array.isArray(nested) ? nested : [value];
    }

    return raw.filter((item) => this.isRecord(item)).map((item) => {
      const review = item as Record<string, unknown>;
      const ratingValue =
        review['rating'] ?? review['review_rating'] ?? review['score'] ??
        (this.isRecord(review['reviewRating']) ? review['reviewRating'] && (review['reviewRating'] as Record<string, unknown>)['ratingValue'] : null);
      const rating =
        typeof ratingValue === 'number' ? ratingValue :
        typeof ratingValue === 'string' && Number.isFinite(Number(ratingValue)) ? Number(ratingValue) : null;
      const imageSources = Object.entries(review)
        .filter(([key]) => key.toLowerCase().includes('image') || ['photos', 'media', 'attachments'].includes(key.toLowerCase()))
        .map(([, imageValue]) => imageValue);

      return {
        author: this.readText(review, ['author', 'name', 'user', 'reviewer', 'customer']),
        rating,
        title: this.readText(review, ['title', 'heading', 'subject']),
        text: this.readText(review, ['text', 'review_text', 'reviewBody', 'body', 'content', 'comment', 'description']),
        date: this.readText(review, ['date', 'datePublished', 'date_published', 'created_at', 'time']),
        images: this.collectImages(imageSources)
      };
    });
  }

  reviewGallery(index: number): string[] {
    return this.selectedReviews[index]?.images ?? [];
  }

  activeReviewImage(index: number): string {
    const images = this.reviewGallery(index);
    if (!images.length) {
      return '';
    }
    const position = this.reviewGalleryIndex[index] ?? 0;
    return images[position] ?? images[0];
  }

  moveReviewImage(index: number, step: number): void {
    const images = this.reviewGallery(index);
    if (images.length < 2) {
      return;
    }
    const current = this.reviewGalleryIndex[index] ?? 0;
    this.reviewGalleryIndex[index] = (current + step + images.length) % images.length;
  }

  selectReviewImage(index: number, imageIndex: number): void {
    this.reviewGalleryIndex[index] = imageIndex;
  }

  openLightbox(url: string): void {
    this.lightboxImage = url;
  }

  closeLightbox(): void {
    this.lightboxImage = '';
  }

  productBrand(product: ScraperProduct): string {
    return this.asText(product.brand);
  }

  productModel(product: ScraperProduct): string {
    return this.asText(product['model'] ?? product['model_name']);
  }

  brandModel(product: ScraperProduct): string {
    return [this.productBrand(product), this.productModel(product)]
      .filter((value) => Boolean(value))
      .join(' · ');
  }

  productCategory(product: ScraperProduct): string {
    return this.asText(product['category'] ?? product['product_type']);
  }

  productSeller(product: ScraperProduct): string {
    return this.asText(product['seller_name'] ?? product.seller ?? product['vendor']);
  }

  lastUpdated(product: ScraperProduct): string {
    const raw = product['last_fetched_at'] ?? product['updated_at'] ?? product['price_timestamp'];
    if (typeof raw !== 'string' || !raw.trim()) {
      return '';
    }
    const parsed = new Date(raw);
    return Number.isNaN(parsed.getTime()) ? raw : parsed.toLocaleString();
  }

  productSavings(product: ScraperProduct): string {
    const current = this.numericValue(product.price ?? product['current_price']);
    const original = this.numericValue(product.original_price);
    if (current === null || original === null || original <= current) {
      return '';
    }
    const currency = this.asText(product.currency);
    const amount = (original - current).toLocaleString(undefined, {
      maximumFractionDigits: 2
    });
    return `${currency} ${amount}`.trim();
  }

  private numericValue(value: unknown): number | null {
    if (typeof value === 'number') {
      return value;
    }
    if (typeof value !== 'string') {
      return null;
    }
    const match = value.replace(/,/g, '').match(/\d+(?:\.\d+)?/);
    return match ? Number(match[0]) : null;
  }

  productSpecs(product: ScraperProduct): Array<{ label: string; value: string }> {
    const specs = product['specifications'] ?? product['specs'];
    if (Array.isArray(specs)) {
      return specs
        .filter((item) => this.isRecord(item))
        .map((item) => {
          const record = item as Record<string, unknown>;
          return {
            label: this.labelForKey(this.readText(record, ['key', 'label', 'name', 'title']) || 'Specification'),
            value: this.asText(record['value'] ?? record['text'] ?? record['detail'])
          };
        })
        .filter((entry) => entry.value);
    }
    if (this.isRecord(specs)) {
      return this.objectEntries(specs)
        .map((entry) => ({
          label: this.labelForKey(entry.key),
          value: this.asText(entry.value)
        }))
        .filter((entry) => entry.value);
    }
    return [];
  }

  productDescription(product: ScraperProduct): string {
    return this.asText(product['description']);
  }

  productAttributes(product: ScraperProduct): DetailEntry[] {
    const excluded = new Set([
      'title', 'name', 'product_name', 'price', 'current_price', 'original_price',
      'discount', 'discount_percentage', 'currency', 'image', 'images',
      'product_image', 'additional_images', 'product_url', 'url', 'link',
      'platform', 'website', 'source', 'store', 'marketplace_name', 'scraper_name',
      'brand', 'model', 'model_name', 'category', 'product_type', 'variant',
      'specifications', 'specs', 'description', 'reviews', 'review_details',
      'customer_reviews', 'rating', 'review_count', 'rating_count', 'availability',
      'stock_status', 'stock', 'seller', 'seller_name', 'vendor', 'sku',
      'last_fetched_at', 'updated_at', 'price_timestamp', 'source_title',
      'source_price', 'source_original_price', 'source_discount', 'source'
    ]);

    return Object.keys(product)
      .filter((key) => !excluded.has(key.toLowerCase()))
      .filter((key) => this.hasValue(product[key]))
      .slice(0, 16)
      .map((key) => ({
        key,
        label: this.labelForKey(key),
        kind: this.valueKind(key, product[key]),
        value: product[key]
      }));
  }

  isOverviewKey(key: string): boolean {
    return [
      'title', 'name', 'product_name', 'price', 'current_price', 'original_price',
      'discount', 'discount_percentage', 'currency', 'platform', 'website',
      'source', 'store', 'marketplace_name', 'scraper_name', 'availability',
      'stock', 'stock_status', 'product_url', 'url', 'link', 'image', 'images',
      'product_image', 'additional_images', 'brand', 'model', 'model_name',
      'category', 'product_type', 'variant', 'sku', 'description',
      'specifications', 'specs', 'features', 'highlights', 'rating',
      'rating_count', 'review_count', 'reviews', 'review_details',
      'customer_reviews', 'last_fetched_at', 'updated_at', 'price_timestamp',
      'source_title', 'source_price', 'source_original_price', 'source_discount',
      'source', 'normalized_product_name'
    ].includes(key.toLowerCase());
  }

  private buildDetailSections(product: ScraperProduct): DetailSection[] {
    const entries = this.buildDetailEntries(product).filter((entry) => !this.isOverviewKey(entry.key));
    const sellerKeys = new Set(['seller', 'seller_name', 'seller_rating', 'seller_info', 'seller_information', 'vendor', 'shop', 'merchant']);

    const sections: DetailSection[] = [
      { id: 'seller', title: 'Seller information', entries: [] },
      { id: 'additional', title: 'Additional details', entries: [] }
    ];

    for (const entry of entries) {
      const key = entry.key.toLowerCase();
      if (sellerKeys.has(key) || key.includes('seller') || key.includes('vendor') || key.includes('merchant')) {
        sections[0].entries.push(entry);
      } else {
        sections[1].entries.push(entry);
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

  labelForKey(key: string): string {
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
      return 'text';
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
