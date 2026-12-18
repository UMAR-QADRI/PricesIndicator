import { Routes } from '@angular/router';
import { AdminDashboard } from '../admindashboard/admindashboard';
import { Auth } from '../auth/auth';
import { adminGuard, authGuard } from '../auth/auth.guard';
import { ForgotPassword } from '../forgotpassword/forgotpassword';
import { Otp } from '../otp/otp';
import { UserDashboard } from '../userdashboard/userdashboard';

export const routes: Routes = [
  { path: 'auth', component: Auth },
  { path: 'forgot-password', component: ForgotPassword },
  { path: 'otp', component: Otp },

  {
    path: 'dashboard',
    component: UserDashboard,
    title:'Dashboard',
    canActivate: [authGuard]
  },
  {
    path: 'wishlist',
    component: UserDashboard,
    title: 'Wishlist',
    canActivate: [authGuard],
    data: { view: 'wishlist' }
  },
  {
    path: 'admin',
    component: AdminDashboard,
    title:'AdminDashboard',
    canActivate: [authGuard, adminGuard]
  },

  // Backwards-compatible aliases for links created by earlier builds.


  { path: '', redirectTo: 'auth', pathMatch: 'full' },
  { path: '**', redirectTo: 'auth' }
];
