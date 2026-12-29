import { fullName, deliveryEmail, bcryptLength } from '../input-rules';

import {
  AfterViewInit,
  Component,
} from '@angular/core';

import { CommonModule } from '@angular/common';
import {
  FormBuilder,
  FormGroup,
  FormsModule,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';

import { Router } from '@angular/router';
import { AuthServ } from '../auth-serv';

declare global {
  interface Window {
    google?: {
      accounts: {
        id: {
          initialize: (config: {
            client_id: string;
            callback: (response: { credential: string }) => void;
          }) => void;

          renderButton: (
            parent: HTMLElement,
            options: {
              theme?: string;
              size?: string;
              text?: string;
              shape?: string;
              width?: number;
              logo_alignment?: string;
            }
          ) => void;
        };
      };
    };
  }
}

@Component({
  selector: 'app-auth',
  standalone: true,
  imports: [CommonModule, ReactiveFormsModule, FormsModule],
  templateUrl: './auth.html',
  styleUrl: './auth.css',
})
export class Auth implements AfterViewInit {
  isLogin = true;

  isloginform: FormGroup;
  isSignupform: FormGroup;

  isLoading = false;
  isGoogleLoading = false;
  errorMessage = '';
  successMessage = '';
  showLoginPassword = false;
  showSignupPassword = false;
  showSignupConfirmPassword = false;

  private googleInitialized = false;

  constructor(
    private fb: FormBuilder,
    private router: Router,
    private authe: AuthServ
  ) {
    const successMessage = sessionStorage.getItem(
      'auth_success_message'
    );

    if (successMessage) {
      this.successMessage = successMessage;
      sessionStorage.removeItem('auth_success_message');
    }

    const passwordPattern = /^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[^A-Za-z0-9\s])\S{8,72}$/;

    this.isloginform = this.fb.group({
      email: ['', [Validators.required, Validators.email]],
      password: ['', [Validators.required]],
    });

    this.isSignupform = this.fb.group({
      name: ['', [Validators.required, fullName]],
      email: ['', [Validators.required, deliveryEmail]],
      password: ['', [Validators.required, Validators.pattern(passwordPattern), bcryptLength]],
      confirmpassword: ['', [Validators.required]],
    });
  }

  ngAfterViewInit(): void {
    this.initializeGoogleSignIn();
  }

  private initializeGoogleSignIn(): void {
    const google = window.google;

    if (!google?.accounts?.id || this.googleInitialized) {
      return;
    }

    google.accounts.id.initialize({
      client_id:
        '970728226507-umke92splgbk6ih3b11iub8dj6nk91r8.apps.googleusercontent.com',

      callback: (response: { credential: string }) => {
        this.handleGoogleSignIn(response.credential);
      },
    });

    this.googleInitialized = true;
    this.renderGoogleButton();
  }

  private renderGoogleButton(): void {
    const google = window.google?.accounts.id;

    if (!google) {
      return;
    }

    const container = document.getElementById('googleSignInButton');

    if (container) {
      container.replaceChildren();
      const width = Math.min(300, Math.max(240, container.clientWidth || 300));

      google.renderButton(container, {
        theme: 'outline',
        size: 'large',
        text: 'continue_with',
        shape: 'rectangular',
        width,
        logo_alignment: 'left',
      });
    }
  }

  handleGoogleSignIn(idToken: string): void {
    if (this.isGoogleLoading) {
      return;
    }

    this.isGoogleLoading = true;
    this.errorMessage = '';

    this.authe.googleLogin(idToken).subscribe({
      next: (res) => {
        this.isGoogleLoading = false;

        if (!res.access_token) {
          this.errorMessage = 'The server returned no access token.';
          return;
        }

        this.authe.savetoken(res.access_token);
        if (res.user) {
          this.authe.saveUser(res.user);
        }
        void this.router.navigate([
          res.user?.role === 'admin' ? '/admin' : '/dashboard'
        ]);
      },
      error: (err) => {
        this.isGoogleLoading = false;
        this.errorMessage =
          err.error?.detail || 'Unable to sign in with Google.';
      },
    });
  }

  get loginEmail() { return this.isloginform.get('email'); }
  get loginPassword() { return this.isloginform.get('password'); }
  get signupName() { return this.isSignupform.get('name'); }
  get signupEmail() { return this.isSignupform.get('email'); }
  get signupPassword() { return this.isSignupform.get('password'); }
  get signupConfirmPassword() { return this.isSignupform.get('confirmpassword'); }

  get passwordPolicyMessage(): string {
    return 'Use at least 8 characters with uppercase, lowercase, number, and special character. No spaces.';
  }

  loginsubmit(): void {
    if (this.isloginform.invalid || this.isLoading) {
      this.isloginform.markAllAsTouched();
      return;
    }

    this.isLoading = true;
    this.errorMessage = '';
    this.successMessage = '';

    const payload = this.isloginform.getRawValue();
    this.authe.login({
      email: String(payload.email || '').trim().toLowerCase(),
      password: String(payload.password || '')
    }).subscribe({
      next: (res) => {
        this.isLoading = false;

        if (!res.access_token || !res.user) {
          this.errorMessage = 'Invalid response from the server.';
          return;
        }

        this.authe.savetoken(res.access_token);
        this.authe.saveUser(res.user);
        this.authe.clearOtpSession();

        void this.router.navigate([
          res.user.role === 'admin' ? '/admin' : '/dashboard'
        ]);
      },
      error: (err) => {
        this.isLoading = false;
        this.errorMessage =
          err.error?.detail || 'Login failed. Please try again.';
      },
    });
  }

  signupsubmit(): void {
    if (this.isSignupform.invalid || this.isLoading) {
      this.isSignupform.markAllAsTouched();
      return;
    }

    const { name, email, password, confirmpassword } =
      this.isSignupform.getRawValue();

    if (password !== confirmpassword) {
      this.isSignupform.get('confirmpassword')?.setErrors({ mismatch: true });
      this.errorMessage = 'Passwords do not match.';
      return;
    }

    this.isLoading = true;
    this.errorMessage = '';
    this.successMessage = '';

    this.authe.signup({
      name: name.trim(),
      email: email.trim(),
      password,
    }).subscribe({
      next: (res) => {
        this.isLoading = false;

        if (!res.challenge_id) {
          this.errorMessage = 'Invalid response from the server.';
          return;
        }

        sessionStorage.setItem(
          'otp_challenge_id',
          res.challenge_id
        );
        sessionStorage.setItem(
          'otp_email',
          email.trim().toLowerCase()
        );

        const cooldownSeconds = Math.max(
          0,
          res.resend_after_seconds ?? 0
        );
        sessionStorage.setItem(
          'otp_resend_available_at',
          String(Date.now() + cooldownSeconds * 1000)
        );

        void this.router.navigate(['/otp']);
      },
      error: (err) => {
        this.isLoading = false;
        this.errorMessage =
          err.error?.detail || 'Signup failed. Please try again.';
      },
    });
  }

  openForgotPassword(): void {
    this.errorMessage = '';
    this.successMessage = '';
    void this.router.navigate(['/forgot-password']);
  }

  toggleform(): void {
    this.isLogin = !this.isLogin;
    this.errorMessage = '';
    this.successMessage = '';

    setTimeout(() => this.renderGoogleButton(), 0);
  }
}
