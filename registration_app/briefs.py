"""The task brief each category gets in its confirmation email.

A participant pays, and then has to know what to actually make. The brief is what tells
them: the task, the rules it is judged against, the deadline, and who to ask. It is kept
here rather than in the template so the email, and anything else that needs it later, read
from one place.

To add a category, give it a title, an `about` paragraph and its rules. A category that is
not listed simply gets no brief block in its email - nothing breaks, the participant just
sees the rest of the confirmation.
"""

# Shared by every category. Move a value into a category's own entry if it ever differs.
COMMON = {
    'registration': 'Online',
    'mode': 'Online / WhatsApp, available after registration',
    'deadline': '24/12/2026',
    'coordinator_name': 'Sathish Kumar',
    'coordinator_phone': '9791311511',
}

BRIEFS = {
    'UI/UX Design': {
        'title': 'Design for Everyday Life',
        'about': (
            'Design for Everyday Life challenges participants to turn a real-life problem into '
            'a simple and useful mobile experience. Choose one of the two tasks below. '
            'Digital Wardrobe: show a user adding a clothing item and creating or saving an '
            'outfit, and an AI recommendation. Daily Life Tracker: show a dashboard for at '
            'least five activities, such as sleep, water, expenses, Periods, BMI, Body '
            'measurements, and how a user updates one activity and sees its progress.'
        ),
        'rules': [
            'Choose either the Digital Wardrobe or the Daily Life Tracker. You do not need to '
            'complete both.',
            'Create three to five high-fidelity mobile screens showing the main journey for '
            'your chosen task.',
            'Submit a viewable Figma prototype with clickable connections for that journey.',
            'Include a short problem statement and description of the target user. Explain '
            'your design decisions in up to 100 words.',
            'Low-fidelity wireframes are optional. You do not need to code or build a working '
            'app.',
            'Submit your own work and use only materials you have permission to use. If you '
            'use AI tools, disclose them and explain how they supported your work.',
            'Make sure any shared file or link can be opened by the organisers. The organisers '
            'will request permission before publishing, publicly sharing or commercially using '
            'submitted work.',
            'Entries will be assessed on relevance to the brief and audience, creativity and '
            'originality, skill, execution and clarity, and completion and technical '
            'requirements.',
        ],
    },

    # Still to be written. Each needs a 'title', an 'about' and a list of 'rules', exactly as
    # above; until then these categories send a confirmation without a brief.
    # 'Content Creation': {...},
    # 'Creative Product Ads': {...},
    # 'Product Video Shooting': {...},
    # 'Graphic Design': {...},
}


def brief_for(category: str) -> dict:
    """Return the brief for a category, with the shared fields filled in. {} when none."""
    brief = BRIEFS.get((category or '').strip())
    if not brief:
        return {}
    return {**COMMON, **brief}
