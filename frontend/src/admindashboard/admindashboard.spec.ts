import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of, NEVER, throwError } from 'rxjs';

import { AuthServ } from '../auth-serv';
import { AdminDashboard } from './admindashboard';

describe('AdminDashboard', () => {
  let component: AdminDashboard;
  let fixture: ComponentFixture<AdminDashboard>;

  const admin = {
    id: 1,
    name: 'Test Admin',
    email: 'admin@example.com',
    role: 'admin' as const,
    email_verified: true
  };

  const authStub = {
    checkAdminAccess: () => of({ message: 'Admin access verified.', user: admin }),
    getAdminUsers: () => of({
      items: [],
      total: 0,
      page: 1,
      page_size: 10,
      pages: 1
    }),
    getScrapers: () => of({ scrapers: [] }),
    getAdminOverview: () => of({
      users: { total: 0, verified: 0, blocked: 0 },
      scrapers: { total: 0, active: 0, inactive: 0 },
      analytics: {
        total_searches: 0,
        total_executions: 0,
        successful_executions: 0,
        most_used_scraper: null,
        most_searched_keyword: null
      }
    }),
    getAdminAnalytics: () => of({
      totals: {
        total_searches: 0,
        total_executions: 0,
        successful_executions: 0,
        most_used_scraper: null,
        most_searched_keyword: null
      },
      scrapers: [],
      top_keywords: [],
      distribution: []
    }),
    clearSession: () => undefined,
    logout: () => undefined
  };

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminDashboard],
      providers: [
        provideRouter([]),
        { provide: AuthServ, useValue: authStub }
      ]
    })
    .compileComponents();

    fixture = TestBed.createComponent(AdminDashboard);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  it('validates and saves one product limit', () => {
    const row = { id: 'daraz', name: 'Daraz', enabled: true, available: true, cache_days: 5 };
    const update = jasmine.createSpy().and.returnValue(of({ ...row, product_limit: 24 }));
    Object.assign(authStub, { updateScraperSettings: update });
    component.scrapers = [row];
    for (const value of [null, 0, -1, 101, 1.5, NaN]) {
      component.productLimitDraft[row.id] = value;
      component.saveProductLimit(row);
      expect(component.scraperActionError).toContain('whole number');
    }
    expect(update).not.toHaveBeenCalled();
    component.productLimitDraft[row.id] = 24;
    component.saveProductLimit(row);
    expect(update).toHaveBeenCalledOnceWith('daraz', { product_limit: 24 });
    expect(component.scraperMessage).toContain('24');
    expect(component.scrapers[0].product_limit).toBe(24);
  });

  it('should create', () => {
    expect(component).toBeTruthy();
  });

  it('builds usage segments and daily activity from real analytics data', () => {
    component.analytics = {
      days: 30,
      totals: {
        total_searches: 12,
        cache_hits: 3,
        total_executions: 10,
        successful_executions: 8,
        failed_executions: 1,
        empty_executions: 1,
        total_users: 4,
        most_used_scraper: { id: 'daraz', name: 'Daraz', count: 6 },
        least_used_scraper: { id: 'priceoye', name: 'PriceOye', count: 4 },
        most_searched_keyword: { keyword: 'lays', count: 5 }
      },
      scrapers: [],
      top_keywords: [{ keyword: 'lays', count: 5 }],
      distribution: [
        { id: 'daraz', name: 'Daraz', count: 6, percentage: 60 },
        { id: 'priceoye', name: 'PriceOye', count: 4, percentage: 40 }
      ],
      activity: [
        { date: '2026-12-01', count: 10 },
        { date: '2026-12-02', count: 0 }
      ]
    };

    expect(component.usageSegments[0].percentage).toBe(60);
    expect(component.usageSegments[1].dashOffset).toBe(-60);
    expect(component.activityPeak).toBe(10);
    expect(component.activityPolyline).toBe('0,8 100,42');
    expect(component.keywordBarPercent(5)).toBe(100);
  });

  it('loads listings, confirms removal, refreshes and handles errors', () => {
    const row = {id:42,title:'Test',source:'Store',issues:['Possible duplicate']};
    const listings = jasmine.createSpy().and.returnValues(of({items:[row],more:false}),of({items:[],more:false}));
    const removeListing = jasmine.createSpy().and.returnValue(of(null));
    Object.assign(authStub,{listings,removeListing});
    component.setActiveView('listings');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Possible duplicate');
    const confirm = spyOn(window,'confirm').and.returnValues(false,true,true);
    const target = component.rows[0];
    component.removeListing(target);
    expect(removeListing).not.toHaveBeenCalled();
    component.removeListing(target);
    expect(removeListing).toHaveBeenCalledWith(42);
    expect(component.rows.length).toBe(0);
    expect(component.listingMessage).toContain('removed');
    removeListing.and.returnValue(throwError(() => new Error()));
    component.removeListing(target);
    expect(confirm).toHaveBeenCalledTimes(3);
    expect(component.listingMessage).toContain('Unable');
    expect(component.listingBusy).toBeFalse();
    listings.and.returnValue(NEVER);
    component.review();
    expect(component.listingBusy).toBeTrue();
  });

  it('keeps the same scraper switch through both server-confirmed states', () => {
    const row = { id: 'daraz', name: 'Daraz', enabled: true, available: true, cache_days: 5 };
    const update = jasmine.createSpy().and.callFake((_id: string, enabled: boolean) =>
      of({ ...row, enabled })
    );
    Object.assign(authStub, { updateScraperStatus: update });
    component.scrapers = [row];
    component.setActiveView('scrapers');
    fixture.detectChanges();
    const button = fixture.nativeElement.querySelector('[role="switch"]') as HTMLButtonElement;
    for (const enabled of [false, true]) {
      button.click();
      fixture.detectChanges();
      expect(fixture.nativeElement.querySelector('[role="switch"]')).toBe(button);
      expect(button.getAttribute('aria-checked')).toBe(String(enabled));
      expect(button.disabled).toBeFalse();
    }
    expect(update.calls.allArgs()).toEqual([['daraz', false], ['daraz', true]]);
  });
});
