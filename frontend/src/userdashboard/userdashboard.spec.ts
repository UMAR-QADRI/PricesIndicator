import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { AuthServ } from '../auth-serv';
import { UserDashboard } from './userdashboard';

describe('UserDashboard', () => {
  let component: UserDashboard;
  let fixture: ComponentFixture<UserDashboard>;
  let searchResponse: any;
  let lastSearchArgs: any[] = [];
  let wishlistItems: any[] = [];

  const authStub = {
    getMe: () =>
      of({
        id: 1,
        name: 'Test User',
        email: 'user@example.com',
        role: 'user' as const,
        email_verified: true
      }),
    getScrapers: () =>
      of({
        scrapers: [
          { id: 'daraz', name: 'Daraz', enabled: true, available: true, cache_days: 15 },
          { id: 'priceoye', name: 'PriceOye', enabled: true, available: true, cache_days: 15 }
        ]
      }),
    getWishlist: () => of({ items: wishlistItems }),
    addWishlistItem: (data: any) => {
      const item = { id: 1, ...data, created_at: null };
      wishlistItems = [item];
      return of(item);
    },
    removeWishlistItem: () => {
      wishlistItems = [];
      return of(undefined);
    },
    saveUser: () => undefined,
    readLocalWishlist: () => [],
    writeLocalWishlist: () => undefined,
    searchScrapers: (...args: any[]) => {
      lastSearchArgs = args;
      return of(searchResponse);
    },
    clearSession: () => undefined,
    logout: () => undefined
  };

  beforeEach(async () => {
    wishlistItems = [];
    searchResponse = {
      keyword: 'Lays',
      category: 'groceries',
      category_label: 'Groceries',
      category_source: 'auto',
      marketplaces: [
        { id: 'daraz', name: 'Daraz' },
        { id: 'priceoye', name: 'PriceOye' }
      ],
      results: {
        daraz: [{ title: "Lay's Classic Chips", brand: "Lay's", price: 'PKR 350' }],
        priceoye: []
      },
      errors: {},
      statuses: { daraz: 'success', priceoye: 'success' }
    };

    await TestBed.configureTestingModule({
      imports: [UserDashboard],
      providers: [
        provideRouter([]),
        { provide: AuthServ, useValue: authStub }
      ]
    })
    .compileComponents();

    fixture = TestBed.createComponent(UserDashboard);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('sends the selected category with the search request', () => {
    component.keyword = 'iPhone 17 Pro Max';
    component.category = 'mobiles';
    component.search();

    expect(lastSearchArgs[0]).toBe('iPhone 17 Pro Max');
    expect(lastSearchArgs[2]).toBe('mobiles');
  });

  it('shows scraper-specific empty state and product results', () => {
    component.keyword = 'Lays';
    component.search();
    fixture.detectChanges();

    expect(component.resultGroups.length).toBe(1);
    expect(component.emptyScrapers.map((scraper) => scraper.id)).toEqual(['priceoye']);
    expect(fixture.nativeElement.textContent).not.toContain(
      'The scraper completed successfully, but no relevant products were found for this keyword.'
    );
    expect(fixture.nativeElement.textContent).toContain("Lay's Classic Chips");
  });

  it('renders review image galleries with navigation', () => {
    component.selectProduct(
      {
        title: "Lay's Classic Chips",
        reviews: [
          {
            author: 'Ahmed',
            rating: 4,
            text: 'Great',
            images: ['https://example.com/a.jpg', 'https://example.com/b.jpg']
          }
        ]
      },
      'Daraz'
    );
    fixture.detectChanges();

    expect(component.selectedReviews.length).toBe(1);
    expect(component.activeReviewImage(0)).toBe('https://example.com/a.jpg');
    component.moveReviewImage(0, 1);
    expect(component.activeReviewImage(0)).toBe('https://example.com/b.jpg');
    expect(fixture.nativeElement.querySelectorAll('img[alt="Review image"]').length).toBeGreaterThan(0);
    expect(fixture.nativeElement.textContent).not.toContain('"images"');
  });

  it('renders recorded price history in product details', () => {
    component.selectProduct(
      {
        title: 'Tracked Product',
        price: 'PKR 100',
        currency: 'PKR',
        price_history: [
          {
            old_price: 150,
            new_price: 120,
            currency: 'PKR',
            scraper_name: 'Daraz',
            recorded_at: '2026-01-01T00:00:00Z'
          },
          {
            old_price: 120,
            new_price: 100,
            currency: 'PKR',
            scraper_name: 'Daraz',
            recorded_at: '2026-02-01T00:00:00Z'
          }
        ]
      },
      'Daraz'
    );
    fixture.detectChanges();

    expect(component.priceHistoryPoints(component.selectedProduct!).map(point => point.value))
      .toEqual([150, 120, 100]);
    expect(fixture.nativeElement.textContent).toContain('Price history');
    expect(fixture.nativeElement.querySelector('svg[aria-label="Product price history"]')).toBeTruthy();
  });

  it('shows an empty state instead of a chart when no history exists', () => {
    component.selectProduct({ title: 'Untracked Product', price: 'PKR 100' }, 'Daraz');
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('No price history available for this product yet.');
    expect(fixture.nativeElement.querySelector('svg[aria-label="Product price history"]')).toBeNull();
  });

  it('distinguishes history loading and API error states from an empty history', () => {
    component.selectProduct({ title: 'Loading Product', price: 'PKR 100' }, 'Daraz');
    component.searching = true;
    fixture.detectChanges();

    expect(component.priceHistoryState(component.selectedProduct)).toBe('loading');
    expect(fixture.nativeElement.textContent).toContain('Loading price history...');

    component.searching = false;
    component.searchError = 'History request failed.';
    fixture.detectChanges();

    expect(component.priceHistoryState(component.selectedProduct)).toBe('error');
    expect(fixture.nativeElement.textContent).toContain('Unable to load price history.');
    expect(fixture.nativeElement.textContent).not.toContain('No price history available for this product yet.');
  });

  it('shows the description automatically with a fallback for missing content', () => {
    component.selectProduct({ title: 'Described Product', description: 'First line\nSecond line' }, 'Daraz');
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('First line');
    expect(fixture.nativeElement.textContent).toContain('Second line');

    component.selectProduct({ title: 'Undescribed Product' }, 'Daraz');
    fixture.detectChanges();

    expect(fixture.nativeElement.textContent).toContain('Description unavailable');
  });

  it('renders detail sections without raw null or undefined values', () => {
    component.selectProduct({ title: 'Unknown Product', brand: null, model: undefined }, 'Daraz');
    fixture.detectChanges();

    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Unknown Product');
    expect(text).not.toContain('undefined');
    expect(text).not.toContain('null');
  });

  it('filters results by price without changing the original groups', () => {
    component.keyword = 'Lays';
    component.search();
    component.filterMaxPrice = 300;

    expect(component.resultGroups.length).toBe(1);
    expect(component.resultGroups[0].products.length).toBe(1);
    expect(component.filteredResultGroups.length).toBe(0);
  });

  it('adds and removes a persistent wishlist item', () => {
    component.keyword = 'Lays';
    component.search();
    const product = component.resultGroups[0].products[0];

    component.toggleWishlist(product, 'Daraz');
    expect(component.wishlistItems.length).toBe(1);
    expect(component.isWishlisted(product)).toBeTrue();

    component.toggleWishlist(product, 'Daraz');
    expect(component.wishlistItems.length).toBe(0);
    expect(component.isWishlisted(product)).toBeFalse();
  });

  it('keeps draft filters separate until they are applied', () => {
    component.openFilters();
    component.filterDraftCategory = 'mobiles';
    component.filterDraftMaxPrice = 80000;
    component.closeFilters();

    expect(component.category).toBe('auto');
    expect(component.filterMaxPrice).toBeNull();

    component.openFilters();
    expect(component.filterDraftCategory).toBe('auto');
    expect(component.filterDraftMaxPrice).toBeNull();

    component.filterDraftCategory = 'mobiles';
    component.filterDraftMaxPrice = 80000;
    component.applyFilters();

    expect(component.filtersOpen).toBeFalse();
    expect(component.category).toBe('mobiles');
    expect(component.filterMaxPrice).toBe(80000);
  });

  it('rejects negative price filters before applying them', () => {
    component.filterDraftMinPrice = -1;
    component.applyFilters();
    expect(component.filtersError).toContain('zero or greater');
    expect(component.filterMinPrice).toBeNull();
  });

  it('validates draft marketplace and price ranges', () => {
    component.openFilters();
    component.clearDraftScrapers();
    component.applyFilters();
    expect(component.filtersError).toContain('marketplace');
    expect(component.filtersOpen).toBeTrue();

    component.selectAllDraftScrapers();
    component.filterDraftMinPrice = 900;
    component.filterDraftMaxPrice = 100;
    component.applyFilters();
    expect(component.filtersError).toContain('Minimum price');
    expect(component.filtersOpen).toBeTrue();
  });

  it('applies marketplace preferences to the next search', () => {
    component.openFilters();
    component.toggleDraftScraper('priceoye', {
      target: { checked: false }
    } as unknown as Event);
    component.applyFilters();

    component.keyword = 'Lays';
    component.search();

    expect(component.selectedScraperIds).toEqual(['daraz']);
    expect(lastSearchArgs[1]).toEqual(['daraz']);
  });

  it('sorts results closest to target and flags over-budget items', () => {
    searchResponse = {
      ...searchResponse,
      results: {
        daraz: [
          { title: 'Budget Chips', brand: "Lay's", price: 'PKR 300' },
          { title: 'Mid Chips', brand: "Lay's", price: 'PKR 800' },
          { title: 'Premium Chips', brand: "Lay's", price: 'PKR 1200' }
        ],
        priceoye: []
      }
    };
    component.keyword = 'Lays';
    component.search();

    component.openFilters();
    component.filterDraftTargetBudget = 1000;
    component.applyFilters();

    const titles = component.filteredResultGroups[0].products.map(
      (product) => product.title
    );
    expect(titles).toEqual(['Mid Chips', 'Budget Chips']);
    expect(
      component.filteredResultGroups[0].products.every(
        (product) => !component.isOverBudget(product)
      )
    ).toBeTrue();

    component.openFilters();
    component.filterDraftTargetBudget = 50;
    component.applyFilters();

    expect(component.filteredResultGroups[0].products[0].title).toBe(
      'Budget Chips'
    );
    expect(component.isOverBudget(component.filteredResultGroups[0].products[0])).toBeTrue();
  });

  it('keeps products with unavailable prices when price filters are applied', () => {
    searchResponse = {
      ...searchResponse,
      results: {
        daraz: [
          { title: 'Mid Chips', brand: "Lay's", price: 'PKR 800' },
          { title: 'Unknown Price Chips', brand: "Lay's", price: '' }
        ],
        priceoye: []
      }
    };
    component.keyword = 'Lays';
    component.search();

    component.openFilters();
    component.filterDraftMinPrice = 500;
    component.applyFilters();

    expect(
      component.filteredResultGroups[0].products.map((product) => product.title)
    ).toEqual(['Mid Chips', 'Unknown Price Chips']);

    component.openFilters();
    component.filterDraftMinPrice = null;
    component.filterDraftTargetBudget = 1000;
    component.applyFilters();

    const titles = component.filteredResultGroups[0].products.map(
      (product) => product.title
    );
    expect(titles[0]).toBe('Mid Chips');
    expect(titles).toContain('Unknown Price Chips');
  });

  it('identifies stores with accessible logos and lists only empty names', () => {
    searchResponse.durations = { daraz: 2.5 };
    searchResponse.statuses.priceoye = 'empty';
    component.keyword = 'Lays';
    component.search();
    fixture.detectChanges();
    const host = fixture.nativeElement as HTMLElement;
    const logo = host.querySelector('img[alt="Daraz"]') as HTMLImageElement;
    expect(logo.src).toContain('/marketplaces/daraz.png');
    const strip = logo.parentElement!.parentElement!;
    expect(strip.querySelectorAll('img').length).toBe(2);
    expect(strip.textContent?.trim()).toBe('');
    const heading = Array.from(host.querySelectorAll('h2')).find(h => h.textContent?.includes('No matching data'));
    expect(heading?.nextElementSibling?.textContent?.trim()).toBe('PriceOye');
    logo.dispatchEvent(new Event('error'));
    fixture.detectChanges();
    expect(host.textContent).toContain('Daraz');
  });

  it('shows no results message when every scraper is empty', () => {
    searchResponse = {
      keyword: 'Unsupported',
      category: 'general',
      category_label: 'General / Other',
      category_source: 'auto',
      marketplaces: [
        { id: 'daraz', name: 'Daraz' },
        { id: 'priceoye', name: 'PriceOye' }
      ],
      results: { daraz: [], priceoye: [] },
      errors: {},
      statuses: { daraz: 'success', priceoye: 'success' },
      message: 'No matching products found.'
    };
    component.keyword = 'Unsupported';
    component.search();
    fixture.detectChanges();

    expect(component.resultGroups.length).toBe(0);
    expect(fixture.nativeElement.textContent).toContain('No products found for "Unsupported".');
  });

  it('ranks keyword offers across variants within a currency before the stores, with real links and logos', () => {
    const title = 'Samsung Galaxy S25 Ultra 256GB';
    const offer = (price: number, store: string, currency = 'PKR') => ({
      price, comparison_price: price, currency, title, keyword_match: true, match_status: 'uncertain',
      equivalence_group: null, product_url: 'https://example.org/' + store,
      availability: 'InStock', image: 'data:,'
    });
    const stores = ['daraz','priceoye','mega','naheed'];
    component.scrapers = stores.map(id => ({id, name: id, enabled:true, available:true, cache_days:5}));
    component.selectedScraperIds = stores;
    searchResponse.marketplaces = component.scrapers;
    searchResponse.results = {
      daraz: [offer(310000,'daraz'), offer(311000,'daraz2'), offer(15,'other','USD')],
      priceoye: [offer(305000,'priceoye'), {...offer(1,'bad'),keyword_match:false,match_status:'different',title:'S24'}],
      mega: [offer(315000,'mega'), {...offer(2,'sold'),availability:'OutOfStock'}],
      naheed: [offer(299000,'naheed'), {...offer(3,'zero'),comparison_price:null}]
    };
    component.keyword = title;
    component.search();
    fixture.detectChanges();
    const root = fixture.nativeElement as HTMLElement;
    const panel = root.querySelector('[aria-label="Top 3 Cheapest Deals"]')!;
    expect(panel.querySelectorAll('article').length).toBe(3);
    expect(panel.textContent).toContain(title);
    expect(panel.textContent).toContain('299,000');
    expect(panel.querySelector('img')!.src).toContain('/naheed.png');
    expect(panel.querySelector('a')!.href).toBe('https://example.org/naheed');
    expect(panel.querySelector('a')!.target).toBe('_blank');
    expect(panel.compareDocumentPosition(panel.parentElement!.querySelector('.space-y-6')!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(component.comparisons.deals.map(d => d.price)).toEqual([299000,305000,310000]);
    component.comparisonKey = 'USD';
    expect(component.comparisons.deals.length).toBe(1);
    component.stock = 'out';
    fixture.detectChanges();
    expect(panel.textContent).toContain('No matching deals');
  });

  it('combines stock, bounds and global price direction without mutating results', () => {
    searchResponse.results = {daraz:[{price:30,availability:'In Stock'},{price:10,availability:'InStock'},{}],
      priceoye:[{price:20,availability:'InStock'},{price:5,availability:'Sold Out'}]};
    component.keyword = 'tea';
    component.search();
    const prices = () => component.filteredResultGroups.flatMap(g => g.products.map(p => p.price));
    component.openFilters();
    component.draftStock = 'in';
    component.draftOrder = 'asc';
    component.filterDraftMinPrice = 15;
    component.applyFilters();
    expect(prices()).toEqual([20,30]);
    component.order = 'desc';
    expect(prices()).toEqual([30,20]);
    component.stock = 'out';
    component.filterMinPrice = null;
    expect(prices()).toEqual([5]);
    component.stock = 'all';
    expect(prices()).toEqual([30,20,10,5,undefined]);
    component.clearFilters();
    expect(prices()).toEqual([30,10,undefined,20,5]);
    expect(component.freshness({},5)).toContain('unknown');
    expect(component.freshness({last_fetched_at:new Date().toISOString()},5)).toContain('Within');
    expect(component.freshness({last_fetched_at:'2020-01-01'},5)).toContain('stale');
  });

  for (const query of ['iPhone 17 Pro Max', 'Samsung Galaxy S25 Ultra', 'Redmi Note 14', 'HP Laptop']) {
    it('shows mixed configurations for ' + query, () => {
      const offer = (id: string, price: number | null, size: string, currency = 'PKR') => ({
        title: query + ' ' + size, keyword_match: true, comparison_price: price, price, currency,
        product_url: 'https://example.org/' + id, variant_details: 'Storage: ' + size,
        equivalence_group: query + size
      });
      searchResponse.results = {
        daraz: [offer('a',320,'256GB'), offer('b',300,'256GB'), offer('c',1,'1TB','USD')],
        priceoye: [offer('d',310,'512GB'), offer('e',null,'128GB')]
      };
      component.keyword = query;
      component.search();
      fixture.detectChanges();
      const panel = fixture.nativeElement.querySelector('[aria-label="Top 3 Cheapest Deals"]');
      expect(component.comparisons.deals.map(d => d.price)).toEqual([300,310]);
      expect(panel.textContent).toContain('Storage: 512GB');
      expect(panel.textContent).toContain('Storage: 256GB');
      expect(panel.textContent).not.toContain('No matching deals');
    });
  }
});
