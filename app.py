from datetime import datetime
from functools import wraps
import json
import os
import re as _re

from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

try:
    from groq import Groq
    _HAS_GROQ = True
except ImportError:
    _HAS_GROQ = False


load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv('SECRET_KEY', 'change_this_secret_key')
app.config['UPLOAD_FOLDER'] = 'uploads/verification_docs'
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024
app.config['ALLOWED_EXTENSIONS'] = {'pdf', 'jpg', 'jpeg', 'png'}



# Cloud DB support: set DATABASE_URL to a PostgreSQL connection string.
database_url = os.getenv('DATABASE_URL', 'sqlite:///volunteermatcher.db')
# Normalize postgres:// → postgresql://
if database_url.startswith('postgres://'):
    database_url = database_url.replace('postgres://', 'postgresql://', 1)
# Auto-detect available PostgreSQL driver; fall back to SQLite if none found
if database_url.startswith('postgresql://'):
    try:
        import psycopg  # noqa: F401  (psycopg3)
        database_url = database_url.replace('postgresql://', 'postgresql+psycopg://', 1)
    except ImportError:
        try:
            import psycopg2  # noqa: F401
            database_url = database_url.replace('postgresql://', 'postgresql+psycopg2://', 1)
        except ImportError:
            print('[VolunMatch] No PostgreSQL driver found. Falling back to SQLite.')
            database_url = 'sqlite:///volunteermatcher.db'

app.config['SQLALCHEMY_DATABASE_URI'] = database_url
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)


class Volunteer(db.Model):
    __tablename__ = 'volunteers'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    location = db.Column(db.String(255), default='')
    interests_text = db.Column(db.Text, default='')
    skills_text = db.Column(db.Text, default='')
    availability = db.Column(db.String(50), default='')
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    applications = db.relationship('Application', backref='volunteer', lazy=True)


class Organization(db.Model):
    __tablename__ = 'organizations'

    id = db.Column(db.Integer, primary_key=True)
    org_id = db.Column(db.String(30), unique=True, nullable=False)
    name = db.Column(db.String(255), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    phone = db.Column(db.String(50), default='')
    address = db.Column(db.Text, default='')
    org_type = db.Column(db.String(120), default='')
    registration_number = db.Column(db.String(120), default='')
    website = db.Column(db.String(255), default='')
    description = db.Column(db.Text, default='')
    verification_doc = db.Column(db.String(400), default='')
    verified = db.Column(db.Boolean, default=False)
    submitted_date = db.Column(db.String(50), default='')

    opportunities = db.relationship('Opportunity', backref='organization_obj', lazy=True)


class Opportunity(db.Model):
    __tablename__ = 'opportunities'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(255), nullable=False)
    organization = db.Column(db.String(255), nullable=False)
    category = db.Column(db.String(120), nullable=False)
    location = db.Column(db.String(255), nullable=False)
    duration = db.Column(db.String(120), nullable=False)
    skills_text = db.Column(db.Text, default='')
    description = db.Column(db.Text, nullable=False)
    impact = db.Column(db.String(255), default='Community impact in progress')
    date = db.Column(db.String(80), default='Ongoing')
    posted_by = db.Column(db.String(100), default='')
    org_ref_id = db.Column(db.Integer, db.ForeignKey('organizations.id'), nullable=True)

    applications = db.relationship('Application', backref='opportunity', lazy=True)


class Admin(db.Model):
    __tablename__ = 'admins'

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Application(db.Model):
    __tablename__ = 'applications'

    id = db.Column(db.Integer, primary_key=True)
    volunteer_id = db.Column(db.Integer, db.ForeignKey('volunteers.id'), nullable=False)
    opportunity_id = db.Column(db.Integer, db.ForeignKey('opportunities.id'), nullable=False)
    status = db.Column(db.String(30), default='Pending')
    applied_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('volunteer_id', 'opportunity_id', name='uq_volunteer_opportunity'),
    )


class Notification(db.Model):
    __tablename__ = 'notifications'

    id = db.Column(db.Integer, primary_key=True)
    volunteer_id = db.Column(db.Integer, db.ForeignKey('volunteers.id'), nullable=False)
    message = db.Column(db.Text, nullable=False)
    type = db.Column(db.String(30), default='info')   # info | success | warning
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SavedOpportunity(db.Model):
    __tablename__ = 'saved_opportunities'

    id = db.Column(db.Integer, primary_key=True)
    volunteer_id = db.Column(db.Integer, db.ForeignKey('volunteers.id'), nullable=False)
    opportunity_id = db.Column(db.Integer, db.ForeignKey('opportunities.id'), nullable=False)
    saved_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('volunteer_id', 'opportunity_id', name='uq_saved_vol_opp'),
    )


SAMPLE_BADGES = [
    {'name': 'First Step', 'icon': 'Star', 'earned': True, 'description': 'Completed first volunteering event'},
    {'name': 'Educator', 'icon': 'Book', 'earned': True, 'description': 'Volunteered in education sector'},
    {'name': '10 Hours', 'icon': 'Clock', 'earned': True, 'description': 'Completed 10 volunteer hours'},
    {'name': 'Team Player', 'icon': 'Team', 'earned': False, 'description': 'Participated in 3 group events'},
    {'name': '50 Hours', 'icon': 'Trophy', 'earned': False, 'description': 'Reached 50 volunteer hours'},
    {'name': 'Community Champion', 'icon': 'Crown', 'earned': False, 'description': 'Completed 20+ events'}
]


SAMPLE_OPPORTUNITIES = [
    {
        'title': 'Teaching Underprivileged Children',
        'organization': 'Education for All NGO',
        'category': 'Education',
        'location': 'Coimbatore',
        'duration': '2-3 hours/week',
        'skills': ['Teaching', 'Communication', 'Patience'],
        'description': 'Help teach basic literacy and numeracy to underprivileged children in rural areas.',
        'impact': '50+ children impacted',
        'date': 'Ongoing',
        'posted_by': 'org_001'
    },
    {
        'title': 'Environmental Cleanup Drive',
        'organization': 'Green Earth Foundation',
        'category': 'Environment',
        'location': 'Perur Lake, Coimbatore',
        'duration': '4 hours (One-time)',
        'skills': ['Physical Work', 'Teamwork'],
        'description': 'Join us for a community cleanup drive to restore the beauty of Perur Lake.',
        'impact': '2 tons of waste removed',
        'date': 'Ongoing',
        'posted_by': 'org_002'
    },
    {
        'title': 'Healthcare Awareness Campaign',
        'organization': 'Community Health Initiative',
        'category': 'Health',
        'location': 'Gandhipuram, Coimbatore',
        'duration': '3 hours/week',
        'skills': ['Public Speaking', 'Healthcare Knowledge'],
        'description': 'Spread awareness about preventive healthcare and hygiene in local communities.',
        'impact': '500+ people reached',
        'date': 'Ongoing',
        'posted_by': 'org_003'
    },
    {
        'title': 'Food Distribution for Homeless',
        'organization': 'Feed the Hungry',
        'category': 'Social Welfare',
        'location': 'RS Puram, Coimbatore',
        'duration': '2 hours (Weekly)',
        'skills': ['Organization', 'Empathy'],
        'description': 'Assist in preparing and distributing meals to homeless individuals.',
        'impact': '100+ meals served weekly',
        'date': 'Every Sunday',
        'posted_by': 'org_004'
    },
    {
        'title': 'Animal Shelter Support',
        'organization': 'Paws and Claws Rescue',
        'category': 'Animal Welfare',
        'location': 'Saravanampatti, Coimbatore',
        'duration': '3-4 hours/week',
        'skills': ['Animal Care', 'Physical Work'],
        'description': 'Help care for rescued animals, including feeding, cleaning, and playtime.',
        'impact': '30+ animals cared for',
        'date': 'Ongoing',
        'posted_by': 'org_005'
    },
    {
        'title': 'Digital Literacy for Seniors',
        'organization': 'Tech for All',
        'category': 'Technology',
        'location': 'Peelamedu, Coimbatore',
        'duration': '2 hours/week',
        'skills': ['Technology', 'Teaching', 'Patience'],
        'description': 'Teach elderly citizens how to use smartphones and online services.',
        'impact': '25+ seniors trained',
        'date': 'Ongoing',
        'posted_by': 'org_006'
    },
    {
        'title': 'Art Therapy for Special Needs Children',
        'organization': 'Rainbow Special School',
        'category': 'Arts and Culture',
        'location': 'Saibaba Colony, Coimbatore',
        'duration': '2 hours/week',
        'skills': ['Art', 'Creativity', 'Empathy'],
        'description': 'Conduct art and craft sessions for children with special needs.',
        'impact': '15+ children benefit',
        'date': 'Ongoing',
        'posted_by': 'org_007'
    },
    {
        'title': 'Sports Coaching for Youth',
        'organization': 'Play for Change Foundation',
        'category': 'Sports',
        'location': 'Corporation Ground, Coimbatore',
        'duration': '3 hours/week',
        'skills': ['Sports', 'Coaching', 'Leadership'],
        'description': 'Coach cricket, football, or badminton to underprivileged youth.',
        'impact': '60+ youth trained',
        'date': 'Ongoing',
        'posted_by': 'org_008'
    }
]


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in app.config['ALLOWED_EXTENSIONS']


def list_to_text(values):
    return ','.join(value.strip() for value in values if value.strip())


def text_to_list(value):
    if not value:
        return []
    return [item.strip() for item in value.split(',') if item.strip()]


def status_badge(status):
    status_lower = status.lower()
    if status_lower == 'approved':
        return 'approved'
    if status_lower == 'rejected':
        return 'rejected'
    return 'pending'


def opportunity_to_view(opp):
    return {
        'id': opp.id,
        'title': opp.title,
        'organization': opp.organization,
        'category': opp.category,
        'location': opp.location,
        'duration': opp.duration,
        'skills': text_to_list(opp.skills_text),
        'description': opp.description,
        'impact': opp.impact,
        'date': opp.date,
        'posted_by': opp.posted_by
    }


def recommendation_score(opp_view, interests, skills):
    score = 0
    if opp_view['category'] in interests:
        score += 3
    score += sum(1 for skill in skills if skill in opp_view['skills'])
    return score


def login_required(role=None):
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if 'user_type' not in session:
                flash('Please login first.', 'error')
                if role == 'admin':
                    return redirect(url_for('admin_login'))
                return redirect(url_for('index'))
            if role and session.get('user_type') != role:
                flash('Unauthorized access.', 'error')
                if role == 'admin':
                    return redirect(url_for('admin_login'))
                return redirect(url_for('index'))
            return f(*args, **kwargs)
        return wrapper
    return decorator


def seed_opportunities_if_empty():
    if Opportunity.query.count() > 0:
        return

    for item in SAMPLE_OPPORTUNITIES:
        db.session.add(
            Opportunity(
                title=item['title'],
                organization=item['organization'],
                category=item['category'],
                location=item['location'],
                duration=item['duration'],
                skills_text=list_to_text(item['skills']),
                description=item['description'],
                impact=item['impact'],
                date=item['date'],
                posted_by=item['posted_by']
            )
        )
    db.session.commit()


def seed_admin_if_empty():
    if Admin.query.count() == 0:
        admin = Admin(email='shailesh@volunmatch.com')
        admin.set_password('admin123')
        db.session.add(admin)
        db.session.commit()


with app.app_context():
    try:
        db.create_all()
        seed_opportunities_if_empty()
        seed_admin_if_empty()
    except Exception as _db_err:
        print(f'[VolunMatch] Database initialisation error: {_db_err}')
        raise


# ── Notification helper ───────────────────────────────────────────────────────

def create_notification(volunteer_id, message, notif_type='info'):
    """Add a notification row; caller is responsible for db.session.commit()."""
    notif = Notification(volunteer_id=volunteer_id, message=message, type=notif_type)
    db.session.add(notif)


@app.context_processor
def inject_notification_count():
    """Inject unread notification count into every template for volunteers."""
    count = 0
    if session.get('user_type') == 'volunteer':
        email = session.get('email')
        vol = Volunteer.query.filter_by(email=email).first()
        if vol:
            count = Notification.query.filter_by(volunteer_id=vol.id, is_read=False).count()
    return {'unread_notif_count': count}


def profile_completeness(volunteer):
    """Return 0-100 score indicating how complete a volunteer's profile is."""
    fields = [
        volunteer.name,
        volunteer.location,
        volunteer.interests_text,
        volunteer.skills_text,
        volunteer.availability,
    ]
    filled = sum(1 for f in fields if f and f.strip())
    return int((filled / len(fields)) * 100)


# ─── AI / Chatbot Configuration ─────────────────────────────────────────────

GROQ_API_KEY = os.getenv('GROQ_API_KEY', '')
_groq_client = None
if _HAS_GROQ and GROQ_API_KEY:
    _groq_client = Groq(api_key=GROQ_API_KEY)
    print('[VolunMatch] Groq AI client initialized successfully')
else:
    print(f'[VolunMatch] Groq AI NOT initialized (_HAS_GROQ={_HAS_GROQ}, key_set={bool(GROQ_API_KEY)})')

_AI_SYSTEM_PROMPT = """You are VolunMatch AI Mentor, a helpful and enthusiastic assistant for a volunteer matching platform.

CAPABILITIES (use the provided tools):
- search_opportunities: Find volunteer opportunities by keyword, category, or location
- get_opportunity_details: Get full details of a specific opportunity by ID
- apply_to_opportunities: Apply the volunteer to one or more opportunities by their IDs
- get_my_applications: Show the user's submitted applications and statuses
- get_my_dashboard: Show volunteer dashboard stats (hours, events, rank, badges)
- get_my_profile: Show the current user's profile information

RULES:
1. When listing opportunities, always mention their ID number, title, organization, category, location, and duration.
2. When the user asks to apply, call apply_to_opportunities with the requested IDs.
3. If the user says "apply to all" after a search, apply to all opportunity IDs from the search results.
4. If the user is not logged in as a volunteer, tell them to log in first.
5. Keep responses concise, friendly, and encouraging.
6. Use **bold** for important items and bullet points for lists.
7. After applying, summarise what happened.

CURRENT USER:
{user_info}"""

_AI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_opportunities",
            "description": "Search for volunteer opportunities. Call this whenever the user wants to find, browse, list, see, or get recommendations for opportunities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords to search in titles, descriptions, and skills"},
                    "category": {"type": "string", "description": "Category filter: Education, Environment, Health, Social Welfare, Animal Welfare, Technology, Arts and Culture, or Sports"},
                    "location": {"type": "string", "description": "Location filter"}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_opportunity_details",
            "description": "Get full details of a specific opportunity by its ID number.",
            "parameters": {
                "type": "object",
                "properties": {
                    "opportunity_id": {"type": "integer", "description": "The opportunity ID number"}
                },
                "required": ["opportunity_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "apply_to_opportunities",
            "description": "Apply the current logged-in volunteer to one or more opportunities by their ID numbers. Only works for logged-in volunteers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "opportunity_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "List of opportunity ID numbers to apply to"
                    }
                },
                "required": ["opportunity_ids"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_applications",
            "description": "Get the current volunteer's submitted applications and their statuses.",
            "parameters": {"type": "object", "properties": {}, "required": []}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_dashboard",
            "description": "Get the current volunteer's dashboard stats: total hours, events completed, impact score, rank, and badges.",
            "parameters": {"type": "object", "properties": {}, "required": []}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_my_profile",
            "description": "Get the current user's profile information.",
            "parameters": {"type": "object", "properties": {}, "required": []}
        }
    }
]


def _build_user_context():
    user_type = session.get('user_type', 'guest')
    if user_type == 'volunteer':
        return (
            f"Type: Volunteer (logged in)\n"
            f"Name: {session.get('name', '')}\n"
            f"Email: {session.get('email', '')}\n"
            f"Location: {session.get('location', 'Not set')}\n"
            f"Interests: {', '.join(session.get('interests', [])) or 'Not set'}\n"
            f"Skills: {', '.join(session.get('skills', [])) or 'Not set'}"
        )
    if user_type == 'organization':
        return (
            f"Type: Organization (logged in)\n"
            f"Name: {session.get('org_name', '')}\n"
            f"Note: Organizations cannot apply to opportunities."
        )
    return "Type: Guest (not logged in). Must log in as volunteer to apply."


def _opp_to_dict(opp):
    return {
        'id': opp.id, 'title': opp.title, 'organization': opp.organization,
        'category': opp.category, 'location': opp.location, 'duration': opp.duration,
        'skills': text_to_list(opp.skills_text), 'description': opp.description,
        'impact': opp.impact, 'date': opp.date
    }


def _exec_search(query='', category='', location=''):
    q = Opportunity.query
    if category:
        q = q.filter(Opportunity.category.ilike(f'%{category}%'))
    if location:
        q = q.filter(Opportunity.location.ilike(f'%{location}%'))
    if query:
        q = q.filter(db.or_(
            Opportunity.title.ilike(f'%{query}%'),
            Opportunity.description.ilike(f'%{query}%'),
            Opportunity.skills_text.ilike(f'%{query}%'),
            Opportunity.category.ilike(f'%{query}%')
        ))
    results = q.order_by(Opportunity.id).limit(8).all()
    opps = [_opp_to_dict(o) for o in results]
    return {'count': len(opps), 'opportunities': opps}


def _exec_details(opportunity_id=None):
    opp = db.session.get(Opportunity, opportunity_id) if opportunity_id else None
    if not opp:
        return {'error': f'Opportunity {opportunity_id} not found'}
    return {'opportunity': _opp_to_dict(opp)}


def _exec_apply(opportunity_ids=None):
    if session.get('user_type') != 'volunteer':
        return {'success': False, 'message': 'You must be logged in as a volunteer to apply.', 'results': []}
    if not opportunity_ids:
        return {'success': False, 'message': 'No opportunity IDs provided.', 'results': []}
    volunteer = Volunteer.query.filter_by(email=session.get('email')).first()
    if not volunteer:
        return {'success': False, 'message': 'Volunteer account not found.', 'results': []}
    results = []
    for oid in opportunity_ids:
        opp = db.session.get(Opportunity, oid)
        if not opp:
            results.append({'id': oid, 'title': '?', 'status': 'error', 'message': f'Opportunity #{oid} not found'})
            continue
        if Application.query.filter_by(volunteer_id=volunteer.id, opportunity_id=oid).first():
            results.append({'id': oid, 'title': opp.title, 'status': 'already_applied', 'message': f'Already applied to "{opp.title}"'})
            continue
        db.session.add(Application(volunteer_id=volunteer.id, opportunity_id=oid, status='Pending'))
        results.append({'id': oid, 'title': opp.title, 'status': 'success', 'message': f'Applied to "{opp.title}"'})
    db.session.commit()
    return {'success': True, 'results': results}


def _exec_my_applications():
    if session.get('user_type') != 'volunteer':
        return {'error': 'Not logged in as volunteer'}
    v = Volunteer.query.filter_by(email=session.get('email')).first()
    if not v:
        return {'error': 'Volunteer not found'}
    apps = Application.query.filter_by(volunteer_id=v.id).all()
    return {'applications': [
        {'id': a.id, 'opportunity_title': a.opportunity.title, 'organization': a.opportunity.organization,
         'status': a.status, 'applied_at': a.applied_at.strftime('%b %d, %Y')}
        for a in apps
    ]}


def _exec_my_dashboard():
    if session.get('user_type') != 'volunteer':
        return {'error': 'Not logged in as volunteer'}
    v = Volunteer.query.filter_by(email=session.get('email')).first()
    if not v:
        return {'error': 'Volunteer not found'}
    apps = Application.query.filter_by(volunteer_id=v.id).all()
    approved = [a for a in apps if a.status.lower() == 'approved']
    hours = len(approved) * 3
    return {
        'total_hours': hours, 'events_completed': len(approved),
        'total_applications': len(apps),
        'impact_score': min(100, 40 + len(apps) * 8 + len(approved) * 12),
        'rank': 'Bronze' if hours < 20 else ('Silver' if hours < 50 else 'Gold'),
        'badges_earned': sum(1 for b in SAMPLE_BADGES if b['earned'])
    }


def _exec_my_profile():
    ut = session.get('user_type')
    if ut == 'volunteer':
        v = Volunteer.query.filter_by(email=session.get('email')).first()
        if not v:
            return {'error': 'Volunteer not found'}
        return {'type': 'volunteer', 'name': v.name, 'email': v.email,
                'location': v.location or 'Not set',
                'interests': text_to_list(v.interests_text) or ['Not set'],
                'skills': text_to_list(v.skills_text) or ['Not set'],
                'availability': v.availability or 'Not set'}
    if ut == 'organization':
        org = Organization.query.filter_by(email=session.get('org_email')).first()
        if not org:
            return {'error': 'Organization not found'}
        return {'type': 'organization', 'name': org.name, 'email': org.email, 'verified': org.verified}
    return {'error': 'Not logged in'}


_TOOL_MAP = {
    'search_opportunities': lambda **kw: _exec_search(**kw),
    'get_opportunity_details': lambda **kw: _exec_details(**kw),
    'apply_to_opportunities': lambda **kw: _exec_apply(**kw),
    'get_my_applications': lambda **kw: _exec_my_applications(),
    'get_my_dashboard': lambda **kw: _exec_my_dashboard(),
    'get_my_profile': lambda **kw: _exec_my_profile(),
}


def _process_ai_message(user_message):
    user_info = _build_user_context()
    system_prompt = _AI_SYSTEM_PROMPT.format(user_info=user_info)

    raw_history = session.get('chat_history', [])
    messages = [{"role": "system", "content": system_prompt}]
    for m in raw_history:
        role = "assistant" if m['role'] == 'model' else m['role']
        messages.append({"role": role, "content": m['text']})
    messages.append({"role": "user", "content": user_message})

    collected_opps = []
    collected_actions = []
    _MODEL = 'llama-3.3-70b-versatile'

    def _call_groq(msgs, use_tools=True):
        """Make a Groq API call with retry on tool_use_failed errors."""
        kwargs = dict(model=_MODEL, messages=msgs, max_tokens=1024)
        if use_tools:
            kwargs['tools'] = _AI_TOOLS
            kwargs['tool_choice'] = 'auto'
        for attempt in range(3):
            try:
                return _groq_client.chat.completions.create(**kwargs)
            except Exception as e:
                if 'tool_use_failed' in str(e) and attempt < 2:
                    continue
                raise

    for _ in range(5):
        response = _call_groq(messages)
        choice = response.choices[0]

        if choice.finish_reason != 'tool_calls' or not choice.message.tool_calls:
            break

        # Serialize assistant message with tool calls as a dict
        assistant_msg = {"role": "assistant", "content": choice.message.content or ""}
        assistant_msg["tool_calls"] = [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
            for tc in choice.message.tool_calls
        ]
        messages.append(assistant_msg)

        for tc in choice.message.tool_calls:
            fn_name = tc.function.name
            fn_args = json.loads(tc.function.arguments) if tc.function.arguments else {}
            handler = _TOOL_MAP.get(fn_name)
            result = handler(**fn_args) if handler else {'error': 'Unknown tool'}

            if fn_name == 'search_opportunities' and 'opportunities' in result:
                collected_opps.extend(result['opportunities'])
            elif fn_name == 'get_opportunity_details' and 'opportunity' in result:
                collected_opps.append(result['opportunity'])
            elif fn_name == 'apply_to_opportunities' and 'results' in result:
                collected_actions.extend(result['results'])

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result, default=str)
            })
    else:
        response = _call_groq(messages, use_tools=False)
        choice = response.choices[0]

    reply = choice.message.content or ''

    raw_history.append({'role': 'user', 'text': user_message})
    raw_history.append({'role': 'model', 'text': reply[:500]})
    session['chat_history'] = raw_history[-10:]
    session.modified = True

    return {'response': reply, 'opportunities': collected_opps, 'actions': collected_actions}


def _get_fallback_response(user_message):
    """Database-aware fallback when no Gemini API key is configured."""
    msg = user_message.lower()

    if any(w in msg for w in ['find', 'search', 'show', 'browse', 'list', 'opportunities', 'recommend', 'suggest', 'available']):
        cat_map = {
            'education': 'Education', 'teach': 'Education',
            'environment': 'Environment', 'cleanup': 'Environment', 'green': 'Environment',
            'health': 'Health', 'medical': 'Health',
            'animal': 'Animal Welfare', 'pet': 'Animal Welfare',
            'tech': 'Technology', 'digital': 'Technology',
            'art': 'Arts and Culture', 'sport': 'Sports', 'coach': 'Sports',
            'food': 'Social Welfare', 'social': 'Social Welfare'
        }
        q = Opportunity.query
        for kw, cat in cat_map.items():
            if kw in msg:
                q = q.filter(Opportunity.category.ilike(f'%{cat}%'))
                break
        results = q.limit(6).all()
        if results:
            opps = [_opp_to_dict(o) for o in results]
            return {'response': f'Here are {len(opps)} opportunities I found:', 'opportunities': opps, 'actions': []}
        return {'response': 'No opportunities found matching your criteria. Try a different search.', 'opportunities': [], 'actions': []}

    if 'apply' in msg:
        if session.get('user_type') != 'volunteer':
            return {'response': 'Please log in as a volunteer first to apply for opportunities.', 'opportunities': [], 'actions': []}
        ids = [int(x) for x in _re.findall(r'\b(\d+)\b', msg)]
        if ids:
            result = _exec_apply(ids)
            return {'response': 'Here are the results:', 'opportunities': [], 'actions': result.get('results', [])}
        return {'response': 'Tell me which opportunity IDs to apply to, e.g., "Apply to 1 and 3".', 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['status', 'application', 'my application']):
        if session.get('user_type') == 'volunteer':
            result = _exec_my_applications()
            apps = result.get('applications', [])
            if apps:
                lines = ['**Your Applications:**\n']
                for a in apps:
                    lines.append(f"- **{a['opportunity_title']}** ({a['organization']}) — {a['status']} (applied {a['applied_at']})")
                return {'response': '\n'.join(lines), 'opportunities': [], 'actions': []}
            return {'response': "You haven't applied to any opportunities yet.", 'opportunities': [], 'actions': []}
        return {'response': 'Please log in as a volunteer to see your applications.', 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['dashboard', 'stats', 'hours', 'progress', 'impact', 'rank']):
        if session.get('user_type') == 'volunteer':
            d = _exec_my_dashboard()
            text = (f"**Your Dashboard:**\n- Total Hours: {d['total_hours']}\n"
                    f"- Events Completed: {d['events_completed']}\n- Applications: {d['total_applications']}\n"
                    f"- Impact Score: {d['impact_score']}\n- Rank: {d['rank']} Volunteer")
            return {'response': text, 'opportunities': [], 'actions': []}
        return {'response': 'Please log in as a volunteer to see your dashboard.', 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['badge', 'achievement', 'reward']):
        return {'response': ('**Badges you can earn:**\n'
            '- **First Step** — Complete your first event\n'
            '- **Educator** — Volunteer in education\n'
            '- **10 Hours** — Complete 10 hours\n'
            '- **Team Player** — Join 3 group events\n'
            '- **50 Hours** — Reach 50 hours\n'
            '- **Community Champion** — Complete 20+ events'), 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['profile', 'my profile', 'about me']):
        if session.get('user_type') == 'volunteer':
            p = _exec_my_profile()
            text = (f"**Your Profile:**\n- Name: {p.get('name','')}\n- Location: {p.get('location','')}\n"
                    f"- Interests: {', '.join(p.get('interests',[]))}\n- Skills: {', '.join(p.get('skills',[]))}")
            return {'response': text, 'opportunities': [], 'actions': []}
        return {'response': 'Please log in to see your profile.', 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['hello', 'hi', 'hey', 'help']):
        return {'response': ('👋 Hello! I\'m your Volunteer Mentor. I can help with:\n\n'
            '- **Find opportunities** — "Show me education opportunities"\n'
            '- **Apply** — "Apply to opportunity 1 and 3"\n'
            '- **Check status** — "Show my applications"\n'
            '- **Dashboard** — "Show my stats"\n'
            '- **Profile** — "Show my profile"\n\n'
            'What would you like to do?'), 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['start', 'begin', 'how']):
        return {'response': ('**Getting Started:**\n'
            '1. Register as a volunteer\n'
            '2. Complete your profile with interests and skills\n'
            '3. Browse matched opportunities\n'
            '4. Apply to ones you like\n'
            '5. Track progress on your dashboard'), 'opportunities': [], 'actions': []}

    if any(w in msg for w in ['organization', 'ngo', 'org']):
        return {'response': ('Organizations on VolunMatch can:\n'
            '- Register and get verified by admin\n'
            '- Post volunteer opportunities\n'
            '- Review and manage applications\n'
            '- Track volunteer engagement'), 'opportunities': [], 'actions': []}

    return {'response': ('I can help you with:\n'
        '- Finding volunteer opportunities\n'
        '- Applying to opportunities\n'
        '- Checking your application status\n'
        '- Viewing dashboard stats\n\n'
        'Try: **"Show me opportunities"** or **"Apply to opportunity 1"**'), 'opportunities': [], 'actions': []}


@app.route('/')
def index():
    return render_template('index.html')


@app.route('/volunteer/login', methods=['GET', 'POST'])
def volunteer_login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        volunteer = Volunteer.query.filter_by(email=email).first()

        if not volunteer:
            flash('Volunteer account not found. Please register first.', 'error')
            return redirect(url_for('volunteer_register'))

        # Support plain-text passwords already in DB; auto-upgrade to hash
        password_ok = False
        try:
            password_ok = check_password_hash(volunteer.password, password)
        except Exception:
            pass
        if not password_ok:
            if volunteer.password == password:  # plain-text legacy account
                volunteer.password = generate_password_hash(password)
                db.session.commit()
                password_ok = True
        if not password_ok:
            flash('Invalid email or password.', 'error')
            return redirect(url_for('volunteer_login'))

        session['user_type'] = 'volunteer'
        session['email'] = volunteer.email
        session['name'] = volunteer.name
        session['location'] = volunteer.location or ''
        session['interests'] = text_to_list(volunteer.interests_text)
        session['skills'] = text_to_list(volunteer.skills_text)
        session['availability'] = volunteer.availability or ''

        flash('Login successful.', 'success')
        return redirect(url_for('opportunities'))

    return render_template('volunteer_login.html')


@app.route('/volunteer/register', methods=['GET', 'POST'])
def volunteer_register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        if Volunteer.query.filter_by(email=email).first():
            flash('Email already registered. Please login.', 'warning')
            return redirect(url_for('volunteer_login'))

        volunteer = Volunteer(name=name, email=email, password=generate_password_hash(password))
        db.session.add(volunteer)
        db.session.commit()

        session['user_type'] = 'volunteer'
        session['email'] = email
        session['name'] = name

        flash('Registration successful. Complete your profile.', 'success')
        return redirect(url_for('profile'))

    return render_template('volunteer_register.html')


@app.route('/profile', methods=['GET', 'POST'])
@login_required(role='volunteer')
def profile():
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()

    if not volunteer:
        flash('Volunteer not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        location = request.form.get('location', '').strip()
        interests = request.form.getlist('interests')
        skills = request.form.getlist('skills')
        availability = request.form.get('availability', '')

        volunteer.name = name
        volunteer.location = location
        volunteer.interests_text = list_to_text(interests)
        volunteer.skills_text = list_to_text(skills)
        volunteer.availability = availability
        db.session.commit()

        session['name'] = name
        session['location'] = location
        session['interests'] = interests
        session['skills'] = skills
        session['availability'] = availability

        flash('Profile updated successfully.', 'success')
        return redirect(url_for('opportunities'))

    volunteer_view = {
        'name': volunteer.name,
        'location': volunteer.location or '',
        'interests': text_to_list(volunteer.interests_text),
        'skills': text_to_list(volunteer.skills_text),
        'availability': volunteer.availability or ''
    }
    return render_template('profile.html', volunteer=volunteer_view)


@app.route('/opportunities')
@login_required(role='volunteer')
def opportunities():
    user_interests = session.get('interests', [])
    user_skills = session.get('skills', [])
    email = session.get('email')

    opportunities_raw = Opportunity.query.order_by(Opportunity.id.asc()).all()
    opportunities_view = [opportunity_to_view(item) for item in opportunities_raw]

    scored = [(recommendation_score(opp, user_interests, user_skills), opp) for opp in opportunities_view]
    scored.sort(key=lambda x: x[0], reverse=True)

    volunteer = Volunteer.query.filter_by(email=email).first()
    applied_ids = set()
    saved_ids = set()
    if volunteer:
        applied_ids = {row.opportunity_id for row in Application.query.filter_by(volunteer_id=volunteer.id).all()}
        saved_ids = {row.opportunity_id for row in SavedOpportunity.query.filter_by(volunteer_id=volunteer.id).all()}

    return render_template(
        'opportunities.html',
        opportunities=[item[1] for item in scored],
        user_name=session.get('name', 'Student'),
        applied_ids=applied_ids,
        saved_ids=saved_ids
    )


@app.route('/apply/<int:opportunity_id>', methods=['POST'])
@login_required(role='volunteer')
def apply(opportunity_id):
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()
    opportunity = db.session.get(Opportunity, opportunity_id)

    if not volunteer:
        flash('Volunteer not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    if not opportunity:
        flash('Opportunity not found.', 'error')
        return redirect(url_for('opportunities'))

    existing = Application.query.filter_by(volunteer_id=volunteer.id, opportunity_id=opportunity_id).first()
    if existing:
        flash('You already applied to this opportunity.', 'warning')
        return redirect(url_for('opportunities'))

    application = Application(volunteer_id=volunteer.id, opportunity_id=opportunity_id, status='Pending')
    db.session.add(application)
    db.session.commit()

    flash('Application submitted successfully.', 'success')
    return redirect(url_for('dashboard'))


@app.route('/dashboard')
@login_required(role='volunteer')
def dashboard():
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()

    if not volunteer:
        flash('Volunteer not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    user_apps = Application.query.filter_by(volunteer_id=volunteer.id).all()
    approved_apps = [a for a in user_apps if a.status.lower() == 'approved']

    completed_events = [
        {
            'title': a.opportunity.title,
            'date': a.applied_at.strftime('%b %d, %Y'),
            'hours': 3
        }
        for a in approved_apps
    ]

    total_hours = len(approved_apps) * 3
    stats = {
        'total_hours': total_hours,
        'events_completed': len(approved_apps),
        'impact_score': min(100, 40 + len(user_apps) * 8 + len(approved_apps) * 12),
        'rank': 'Bronze Volunteer' if total_hours < 20 else ('Silver Volunteer' if total_hours < 50 else 'Gold Volunteer')
    }

    badges = []
    for badge in SAMPLE_BADGES:
        current = dict(badge)
        if badge['name'] == 'Team Player':
            current['earned'] = len(approved_apps) >= 3
        elif badge['name'] == '50 Hours':
            current['earned'] = total_hours >= 50
        elif badge['name'] == 'Community Champion':
            current['earned'] = len(approved_apps) >= 20
        badges.append(current)

    applications_view = []
    for item in user_apps:
        applications_view.append(
            {
                'id': item.id,
                'opportunity_title': item.opportunity.title,
                'organization_name': item.opportunity.organization,
                'status': item.status,
                'status_class': status_badge(item.status),
                'applied_at': item.applied_at.strftime('%b %d, %Y')
            }
        )

    return render_template(
        'dashboard.html',
        stats=stats,
        badges=badges,
        completed_events=completed_events,
        applications=applications_view,
        user_name=volunteer.name,
        profile_pct=profile_completeness(volunteer)
    )


@app.route('/organization/login', methods=['GET', 'POST'])
def org_login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        org = Organization.query.filter_by(email=email).first()

        if not org:
            flash('Invalid credentials or organization not found.', 'error')
            return redirect(url_for('org_login'))

        # Support plain-text passwords already in DB; auto-upgrade to hash
        password_ok = False
        try:
            password_ok = check_password_hash(org.password, password)
        except Exception:
            pass
        if not password_ok:
            if org.password == password:  # plain-text legacy account
                org.password = generate_password_hash(password)
                db.session.commit()
                password_ok = True
        if not password_ok:
            flash('Invalid credentials or organization not found.', 'error')
            return redirect(url_for('org_login'))

        if not org.verified:
            flash('Organization is pending verification.', 'warning')
            return redirect(url_for('org_login'))

        session['user_type'] = 'organization'
        session['org_email'] = org.email
        session['org_name'] = org.name

        flash('Login successful.', 'success')
        return redirect(url_for('org_dashboard'))

    return render_template('org_login.html')


@app.route('/organization/register', methods=['GET', 'POST'])
def org_register():
    if request.method == 'POST':
        org_name = request.form.get('org_name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()
        org_type = request.form.get('org_type', '').strip()
        registration_number = request.form.get('registration_number', '').strip()
        website = request.form.get('website', '').strip()
        description = request.form.get('description', '').strip()

        if Organization.query.filter_by(email=email).first():
            flash('Organization already registered. Please login.', 'warning')
            return redirect(url_for('org_login'))

        if 'verification_doc' not in request.files:
            flash('Verification document is required.', 'error')
            return redirect(request.url)

        file = request.files['verification_doc']
        if file.filename == '':
            flash('No file selected.', 'error')
            return redirect(request.url)

        if not allowed_file(file.filename):
            flash('Invalid file type. Upload PDF, JPG, JPEG or PNG.', 'error')
            return redirect(request.url)

        filename = secure_filename(f'{email}_{file.filename}')
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)

        org = Organization(
            org_id=f'org_{Organization.query.count() + 1:03d}',
            name=org_name,
            email=email,
            password=generate_password_hash(password),
            phone=phone,
            address=address,
            org_type=org_type,
            registration_number=registration_number,
            website=website,
            description=description,
            verification_doc=filepath,
            verified=False,
            submitted_date=datetime.now().strftime('%b %d, %Y')
        )

        db.session.add(org)
        db.session.commit()

        flash('Registration submitted. Wait for admin verification.', 'success')
        return redirect(url_for('org_login'))

    return render_template('org_register.html')


@app.route('/organization/dashboard')
@login_required(role='organization')
def org_dashboard():
    org_email = session.get('org_email')
    org = Organization.query.filter_by(email=org_email).first()

    if not org:
        flash('Organization not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    org_opportunities = Opportunity.query.filter(
        (Opportunity.posted_by == org.email) | (Opportunity.posted_by == org.org_id)
    ).all()

    org_opp_ids = [item.id for item in org_opportunities]
    applications = Application.query.filter(Application.opportunity_id.in_(org_opp_ids)).all() if org_opp_ids else []

    stats = {
        'total_volunteers': len({a.volunteer_id for a in applications}),
        'active_events': len(org_opportunities),
        'applications': len(applications),
        'approved_applications': sum(1 for a in applications if a.status.lower() == 'approved'),
        'pending_applications': sum(1 for a in applications if a.status.lower() == 'pending')
    }

    opportunities_view = [opportunity_to_view(item) for item in org_opportunities]
    applications_view = []
    for item in applications:
        applications_view.append(
            {
                'id': item.id,
                'opportunity_title': item.opportunity.title,
                'volunteer_name': item.volunteer.name,
                'volunteer_email': item.volunteer.email,
                'status': item.status,
                'status_class': status_badge(item.status)
            }
        )

    return render_template(
        'org_dashboard.html',
        org={'name': org.name, 'email': org.email, 'verified': org.verified},
        stats=stats,
        opportunities=opportunities_view,
        applications=applications_view
    )


@app.route('/organization/post-opportunity', methods=['GET', 'POST'])
@login_required(role='organization')
def post_opportunity():
    org_email = session.get('org_email')
    org = Organization.query.filter_by(email=org_email).first()

    if not org:
        flash('Organization not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    if request.method == 'POST':
        skills_text = request.form.get('skills', '')
        skills = [item.strip() for item in skills_text.split(',') if item.strip()]
        if not skills:
            skills = ['Communication']

        new_opportunity = Opportunity(
            title=request.form.get('title', '').strip(),
            organization=org.name,
            category=request.form.get('category', '').strip(),
            location=request.form.get('location', '').strip(),
            duration=request.form.get('duration', '').strip(),
            skills_text=list_to_text(skills),
            description=request.form.get('description', '').strip(),
            impact=request.form.get('impact', '').strip() or 'Community impact in progress',
            date=request.form.get('date', '').strip() or 'Ongoing',
            posted_by=org.email,
            org_ref_id=org.id
        )

        required_checks = [new_opportunity.title, new_opportunity.category, new_opportunity.location, new_opportunity.duration, new_opportunity.description]
        if not all(required_checks):
            flash('Please fill all required fields.', 'error')
            return redirect(url_for('post_opportunity'))

        db.session.add(new_opportunity)
        db.session.commit()

        # Notify volunteers whose skills or interests match this opportunity
        opp_skill_set = {s.lower() for s in text_to_list(new_opportunity.skills_text)}
        opp_cat = new_opportunity.category.lower()
        for vol in Volunteer.query.all():
            vol_skills = {s.lower() for s in text_to_list(vol.skills_text)}
            vol_interests = [i.lower() for i in text_to_list(vol.interests_text)]
            skill_match = bool(opp_skill_set & vol_skills)
            interest_match = any(opp_cat in i or i in opp_cat for i in vol_interests)
            if skill_match or interest_match:
                create_notification(
                    vol.id,
                    f'New opportunity matching your profile: "{new_opportunity.title}" by {new_opportunity.organization}.',
                    'info'
                )
        db.session.commit()

        flash('Opportunity posted successfully.', 'success')
        return redirect(url_for('org_dashboard'))

    return render_template('post_opportunity.html')


@app.route('/organization/applications/<int:application_id>/<action>', methods=['POST'])
@login_required(role='organization')
def update_application(application_id, action):
    if action not in {'approve', 'reject'}:
        flash('Invalid action.', 'error')
        return redirect(url_for('org_dashboard'))

    org_email = session.get('org_email')
    org = Organization.query.filter_by(email=org_email).first()
    if not org:
        flash('Organization not found. Please login again.', 'error')
        return redirect(url_for('logout'))

    app_row = db.session.get(Application, application_id)
    if not app_row:
        flash('Application not found.', 'error')
        return redirect(url_for('org_dashboard'))

    if app_row.opportunity.posted_by not in {org.email, org.org_id}:
        flash('Unauthorized application access.', 'error')
        return redirect(url_for('org_dashboard'))

    app_row.status = 'Approved' if action == 'approve' else 'Rejected'

    # Notify volunteer of status change
    notif_type = 'success' if action == 'approve' else 'warning'
    create_notification(
        app_row.volunteer_id,
        f'Your application for "{app_row.opportunity.title}" has been {app_row.status.lower()}.',
        notif_type
    )
    db.session.commit()

    flash(f'Application {app_row.status.lower()}.', 'success')
    return redirect(url_for('org_dashboard'))


@app.route('/chatbot')
def chatbot():
    return render_template('chatbot.html')


@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.get_json(silent=True) or {}
    user_message = data.get('message', '').strip()
    if not user_message:
        return jsonify({'response': 'Please type a message.', 'opportunities': [], 'actions': []})

    if _groq_client:
        try:
            return jsonify(_process_ai_message(user_message))
        except Exception as e:
            import traceback
            traceback.print_exc()
            app.logger.error('Groq API error: %s', e)
            # Fall back to rule-based response on API error
            return jsonify(_get_fallback_response(user_message))

    return jsonify(_get_fallback_response(user_message))


@app.route('/api/chat/clear', methods=['POST'])
def clear_chat():
    session.pop('chat_history', None)
    return jsonify({'status': 'ok'})


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if session.get('user_type') == 'admin':
        return redirect(url_for('admin_dashboard'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        admin = Admin.query.filter_by(email=email).first()
        if admin and admin.check_password(password):
            session['user_type'] = 'admin'
            session['admin_email'] = email
            flash('Admin login successful.', 'success')
            return redirect(url_for('admin_dashboard'))

        flash('Invalid admin credentials.', 'error')
        return redirect(url_for('admin_login'))

    return render_template('admin_login.html')


@app.route('/admin/verifications')
@login_required(role='admin')
def admin_verifications():
    pending = Organization.query.filter_by(verified=False).all()
    all_orgs = Organization.query.all()

    pending_map = {
        org.email: {
            'id': org.id,
            'name': org.name,
            'email': org.email,
            'org_type': org.org_type,
            'registration_number': org.registration_number,
            'submitted_date': org.submitted_date
        }
        for org in pending
    }

    org_map = {
        org.email: {
            'id': org.id,
            'name': org.name,
            'email': org.email,
            'verified': org.verified
        }
        for org in all_orgs
    }

    return render_template('admin_verifications.html', pending=pending_map, organizations=org_map)


@app.route('/admin/verify/<email>')
@login_required(role='admin')
def verify_organization(email):
    org = Organization.query.filter_by(email=email).first()
    if org:
        org.verified = True
        db.session.commit()
        flash(f'Organization {org.name} verified successfully.', 'success')
    else:
        flash('Organization not found.', 'error')
    return redirect(url_for('admin_verifications'))


@app.route('/admin/dashboard')
@login_required(role='admin')
def admin_dashboard():
    stats = {
        'volunteers': Volunteer.query.count(),
        'organizations': Organization.query.count(),
        'verified_orgs': Organization.query.filter_by(verified=True).count(),
        'pending_orgs': Organization.query.filter_by(verified=False).count(),
        'opportunities': Opportunity.query.count(),
        'applications': Application.query.count(),
        'approved_apps': Application.query.filter_by(status='Approved').count(),
        'pending_apps': Application.query.filter_by(status='Pending').count(),
    }
    recent_volunteers = Volunteer.query.order_by(Volunteer.created_at.desc()).limit(5).all()
    recent_orgs = Organization.query.order_by(Organization.id.desc()).limit(5).all()
    return render_template('admin_dashboard.html', stats=stats,
                           recent_volunteers=recent_volunteers, recent_orgs=recent_orgs)


# ── Volunteer Management ──────────────────────────────────────────────────────

@app.route('/admin/volunteers')
@login_required(role='admin')
def admin_volunteers():
    search = request.args.get('q', '').strip()
    if search:
        volunteers = Volunteer.query.filter(
            (Volunteer.name.ilike(f'%{search}%')) | (Volunteer.email.ilike(f'%{search}%'))
        ).order_by(Volunteer.created_at.desc()).all()
    else:
        volunteers = Volunteer.query.order_by(Volunteer.created_at.desc()).all()
    return render_template('admin_volunteers.html', volunteers=volunteers, search=search)


@app.route('/admin/volunteers/add', methods=['GET', 'POST'])
@login_required(role='admin')
def admin_add_volunteer():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '').strip()
        location = request.form.get('location', '').strip()
        interests = request.form.get('interests', '').strip()
        skills = request.form.get('skills', '').strip()
        availability = request.form.get('availability', '').strip()

        if not all([name, email, password]):
            flash('Name, email and password are required.', 'error')
            return redirect(url_for('admin_add_volunteer'))

        if Volunteer.query.filter_by(email=email).first():
            flash('A volunteer with this email already exists.', 'error')
            return redirect(url_for('admin_add_volunteer'))

        volunteer = Volunteer(
            name=name, email=email,
            password=generate_password_hash(password),
            location=location, interests_text=interests,
            skills_text=skills, availability=availability
        )
        db.session.add(volunteer)
        db.session.commit()
        flash(f'Volunteer {name} added successfully.', 'success')
        return redirect(url_for('admin_volunteers'))
    return render_template('admin_edit_volunteer.html', volunteer=None, action='add')


@app.route('/admin/volunteers/<int:volunteer_id>/edit', methods=['GET', 'POST'])
@login_required(role='admin')
def admin_edit_volunteer(volunteer_id):
    volunteer = db.session.get(Volunteer, volunteer_id)
    if not volunteer:
        flash('Volunteer not found.', 'error')
        return redirect(url_for('admin_volunteers'))

    if request.method == 'POST':
        volunteer.name = request.form.get('name', volunteer.name).strip()
        new_email = request.form.get('email', volunteer.email).strip().lower()
        volunteer.location = request.form.get('location', '').strip()
        volunteer.interests_text = request.form.get('interests', '').strip()
        volunteer.skills_text = request.form.get('skills', '').strip()
        volunteer.availability = request.form.get('availability', '').strip()
        new_password = request.form.get('password', '').strip()
        if new_password:
            volunteer.password = generate_password_hash(new_password)
        if new_email != volunteer.email:
            if Volunteer.query.filter_by(email=new_email).first():
                flash('Email already in use by another volunteer.', 'error')
                return render_template('admin_edit_volunteer.html', volunteer=volunteer, action='edit')
            volunteer.email = new_email
        try:
            db.session.commit()
            flash(f'Volunteer {volunteer.name} updated.', 'success')
            return redirect(url_for('admin_volunteers'))
        except IntegrityError:
            db.session.rollback()
            flash('Could not save changes due to a conflict.', 'error')
    return render_template('admin_edit_volunteer.html', volunteer=volunteer, action='edit')


@app.route('/admin/volunteers/<int:volunteer_id>/delete', methods=['POST'])
@login_required(role='admin')
def admin_delete_volunteer(volunteer_id):
    volunteer = db.session.get(Volunteer, volunteer_id)
    if not volunteer:
        flash('Volunteer not found.', 'error')
        return redirect(url_for('admin_volunteers'))
    name = volunteer.name
    Application.query.filter_by(volunteer_id=volunteer_id).delete()
    Notification.query.filter_by(volunteer_id=volunteer_id).delete()
    SavedOpportunity.query.filter_by(volunteer_id=volunteer_id).delete()
    db.session.delete(volunteer)
    db.session.commit()
    flash(f'Volunteer "{name}" removed.', 'success')
    return redirect(url_for('admin_volunteers'))


# ── Organization Management ───────────────────────────────────────────────────

@app.route('/admin/organizations')
@login_required(role='admin')
def admin_organizations():
    search = request.args.get('q', '').strip()
    if search:
        orgs = Organization.query.filter(
            (Organization.name.ilike(f'%{search}%')) | (Organization.email.ilike(f'%{search}%'))
        ).order_by(Organization.id.desc()).all()
    else:
        orgs = Organization.query.order_by(Organization.id.desc()).all()
    return render_template('admin_organizations.html', organizations=orgs, search=search)


@app.route('/admin/organizations/<int:org_id>/edit', methods=['GET', 'POST'])
@login_required(role='admin')
def admin_edit_org(org_id):
    org = db.session.get(Organization, org_id)
    if not org:
        flash('Organization not found.', 'error')
        return redirect(url_for('admin_organizations'))

    if request.method == 'POST':
        org.name = request.form.get('name', org.name).strip()
        new_email = request.form.get('email', org.email).strip().lower()
        org.phone = request.form.get('phone', '').strip()
        org.address = request.form.get('address', '').strip()
        org.org_type = request.form.get('org_type', '').strip()
        org.registration_number = request.form.get('registration_number', '').strip()
        org.website = request.form.get('website', '').strip()
        org.description = request.form.get('description', '').strip()
        org.verified = request.form.get('verified') == 'on'
        if new_email != org.email:
            if Organization.query.filter_by(email=new_email).first():
                flash('Email already in use by another organization.', 'error')
                return render_template('admin_edit_org.html', org=org)
            org.email = new_email
        try:
            db.session.commit()
            flash(f'Organization {org.name} updated.', 'success')
            return redirect(url_for('admin_organizations'))
        except IntegrityError:
            db.session.rollback()
            flash('Could not save changes due to a conflict.', 'error')
    return render_template('admin_edit_org.html', org=org)


@app.route('/admin/organizations/<int:org_id>/delete', methods=['POST'])
@login_required(role='admin')
def admin_delete_org(org_id):
    org = db.session.get(Organization, org_id)
    if not org:
        flash('Organization not found.', 'error')
        return redirect(url_for('admin_organizations'))
    name = org.name
    for opp in list(org.opportunities):
        Application.query.filter_by(opportunity_id=opp.id).delete()
        SavedOpportunity.query.filter_by(opportunity_id=opp.id).delete()
        db.session.delete(opp)
    db.session.delete(org)
    db.session.commit()
    flash(f'Organization "{name}" and all its data removed.', 'success')
    return redirect(url_for('admin_organizations'))


@app.route('/admin/organizations/<int:org_id>/toggle-verify', methods=['POST'])
@login_required(role='admin')
def admin_toggle_verify(org_id):
    org = db.session.get(Organization, org_id)
    if not org:
        flash('Organization not found.', 'error')
        return redirect(url_for('admin_organizations'))
    org.verified = not org.verified
    db.session.commit()
    flash(f'Organization "{org.name}" {"verified" if org.verified else "unverified"}.', 'success')
    return redirect(url_for('admin_organizations'))


# ── Opportunity Management ────────────────────────────────────────────────────

@app.route('/admin/opportunities')
@login_required(role='admin')
def admin_opportunities():
    search = request.args.get('q', '').strip()
    if search:
        opps = Opportunity.query.filter(
            (Opportunity.title.ilike(f'%{search}%')) | (Opportunity.organization.ilike(f'%{search}%'))
        ).order_by(Opportunity.id.desc()).all()
    else:
        opps = Opportunity.query.order_by(Opportunity.id.desc()).all()
    return render_template('admin_opportunities.html', opportunities=opps, search=search)


@app.route('/admin/opportunities/<int:opp_id>/delete', methods=['POST'])
@login_required(role='admin')
def admin_delete_opportunity(opp_id):
    opp = db.session.get(Opportunity, opp_id)
    if not opp:
        flash('Opportunity not found.', 'error')
        return redirect(url_for('admin_opportunities'))
    title = opp.title
    Application.query.filter_by(opportunity_id=opp_id).delete()
    SavedOpportunity.query.filter_by(opportunity_id=opp_id).delete()
    db.session.delete(opp)
    db.session.commit()
    flash(f'Opportunity "{title}" removed.', 'success')
    return redirect(url_for('admin_opportunities'))


# ── Admin Broadcast ───────────────────────────────────────────────────────────

@app.route('/admin/broadcast', methods=['GET', 'POST'])
@login_required(role='admin')
def admin_broadcast():
    if request.method == 'POST':
        message = request.form.get('message', '').strip()
        notif_type = request.form.get('type', 'info')
        if not message:
            flash('Message cannot be empty.', 'error')
            return redirect(url_for('admin_broadcast'))
        volunteers = Volunteer.query.all()
        for vol in volunteers:
            create_notification(vol.id, message, notif_type)
        db.session.commit()
        flash(f'Broadcast sent to {len(volunteers)} volunteer(s).', 'success')
        return redirect(url_for('admin_broadcast'))
    recent = Notification.query.order_by(Notification.created_at.desc()).limit(20).all()
    return render_template('admin_broadcast.html', recent_notifications=recent)


# ── Volunteer Notifications ───────────────────────────────────────────────────

@app.route('/notifications')
@login_required(role='volunteer')
def notifications():
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()
    if not volunteer:
        return redirect(url_for('logout'))
    notifs = Notification.query.filter_by(volunteer_id=volunteer.id).order_by(
        Notification.created_at.desc()
    ).all()
    # Mark all unread as read when visiting the page
    Notification.query.filter_by(volunteer_id=volunteer.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return render_template('notifications.html', notifications=notifs)


@app.route('/api/notifications/mark-read/<int:notif_id>', methods=['POST'])
@login_required(role='volunteer')
def mark_notification_read(notif_id):
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()
    notif = db.session.get(Notification, notif_id)
    if notif and volunteer and notif.volunteer_id == volunteer.id:
        notif.is_read = True
        db.session.commit()
    return jsonify({'status': 'ok'})


# ── Saved / Bookmarked Opportunities ─────────────────────────────────────────

@app.route('/save-opportunity/<int:opp_id>', methods=['POST'])
@login_required(role='volunteer')
def save_opportunity(opp_id):
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()
    if not volunteer:
        return jsonify({'error': 'Not logged in'}), 401
    existing = SavedOpportunity.query.filter_by(volunteer_id=volunteer.id, opportunity_id=opp_id).first()
    if existing:
        db.session.delete(existing)
        db.session.commit()
        return jsonify({'status': 'unsaved'})
    saved = SavedOpportunity(volunteer_id=volunteer.id, opportunity_id=opp_id)
    db.session.add(saved)
    db.session.commit()
    return jsonify({'status': 'saved'})


@app.route('/saved-opportunities')
@login_required(role='volunteer')
def saved_opportunities():
    email = session.get('email')
    volunteer = Volunteer.query.filter_by(email=email).first()
    if not volunteer:
        return redirect(url_for('logout'))
    rows = SavedOpportunity.query.filter_by(volunteer_id=volunteer.id).order_by(
        SavedOpportunity.saved_at.desc()
    ).all()
    opps = []
    for row in rows:
        opp = db.session.get(Opportunity, row.opportunity_id)
        if opp:
            opps.append(opportunity_to_view(opp))
    return render_template('saved_opportunities.html', opportunities=opps)


@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'success')
    return redirect(url_for('index'))


if __name__ == '__main__':
    app.run(debug=True)
