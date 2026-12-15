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
    'Content Creation': {
        'title': 'Write to Convert',
        'about': (
            'Write to Convert invites participants to use words to capture attention and make '
            'products appealing. The challenge is to create advertising copy for laptop stickers '
            'and wall posters. Think about who might buy each product and what would appeal to '
            'them. Your copy should communicate a clear idea and encourage the reader to take '
            'action.'
        ),
        'rules': [
            'Write for both products. For each one, submit two different headlines of no more '
            'than 12 words each.',
            'For each product, submit one complete poster copy containing a headline, supporting '
            'copy of up to 25 words, and a call to action. You may reuse one of your two '
            'headlines.',
            'Include an explanation of up to 100 words in total describing the intended audience '
            'and your ideas for both products.',
            'Submit your work as one Word document or PDF through the submission link. You do '
            'not need to design a poster.',
            'If product details are unavailable, state your assumptions. Do not present unverified '
            'features, prices, reviews, offers, or results as facts.',
            'Submit your own work and use only materials you have permission to use. If you use '
            'AI tools, disclose them and explain how they supported your work.',
            'Make sure any shared file or link can be opened by the organisers. The organisers '
            'will request permission before publishing, publicly sharing or commercially using '
            'submitted work.',
            'Entries will be assessed on relevance to the brief and audience, creativity and '
            'originality, skill, execution and clarity, and completion and technical '
            'requirements.',
        ],
    },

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

    'Creative Product Ads': {
        'title': 'Create to Convert',
        'about': (
            'Create to Convert challenges participants to develop a static social media '
            'advertisement that combines a strong visual idea with clear, persuasive copy. '
            'Choose either laptop stickers or wall posters and create an ad for a Facebook or '
            'Instagram feed. Consider your audience, what may catch their attention, and why '
            'the product would appeal to them.'
        ),
        'rules': [
            'Create one static advertisement for either laptop stickers or wall posters.',
            'The ad must include a headline, supporting copy, an appropriate visual, and a call '
            'to action.',
            'Use a portrait 4:5 format at 1080 x 1350 pixels. Submit the finished ad as a '
            'high-resolution JPG or PNG.',
            'Include an explanation of up to 100 words describing the target audience, '
            'advertising idea, and why it would appeal to them.',
            'You may use any design software. An editable source file is not required at the '
            'entry stage, and you do not need to run the ad or provide sales results.',
            'If product details are unavailable, state your assumptions. Do not present '
            'unverified claims as facts.',
            'Submit your own work and use only materials you have permission to use. If you use '
            'AI tools, disclose them and explain how they supported your work.',
            'Make sure any shared file or link can be opened by the organisers. The organisers '
            'will request permission before publishing, publicly sharing or commercially using '
            'submitted work.',
            'Entries will be assessed on relevance to the brief and audience, creativity and '
            'originality, skill, execution and clarity, and completion and technical '
            'requirements.',
        ],
    },

    'Product Video Shooting': {
        'title': 'Bring a Product to Life',
        'about': (
            'Bring a Product to Life invites participants to create a short promotional video '
            'for any consumer product. Use a creative idea to capture attention, present the '
            'product clearly, and build interest. You may film your own footage, create video '
            'graphics or animation, or combine these approaches. Think about your audience and '
            'end the video with a suitable call to action.'
        ),
        'rules': [
            'Create one product video between 20 and 45 seconds long.',
            'Use a vertical 9:16 format with a minimum resolution of 1080 x 1920 pixels. '
            'Submit the finished video as an MP4 file.',
            'You may use a smartphone or camera, animation, graphics, or a combination. Use your '
            'own footage or assets you have permission to use.',
            'Submit an explanation of up to 100 words describing the concept, target audience, '
            'and intended message. Raw footage and behind-the-scenes images are optional.',
            'If product details are unavailable, state your assumptions. Do not present '
            'unverified claims as facts.',
            'Submit your own work and use only materials you have permission to use. If you use '
            'AI tools, disclose them and explain how they supported your work.',
            'Make sure any shared file or link can be opened by the organisers. The organisers '
            'will request permission before publishing, publicly sharing or commercially using '
            'submitted work.',
            'Entries will be assessed on relevance to the brief and audience, creativity and '
            'originality, skill, execution and clarity, and completion and technical '
            'requirements. The finished video will be assessed whether it uses footage, graphics '
            'or both.',
        ],
    },

    'Graphic Design': {
        'title': 'Create Wall Art',
        'about': (
            'Create Wall Art invites participants to turn an original idea into a piece of '
            'artwork suitable for display in a home, office, or personal space. Explore a style '
            'that reflects your creativity, such as minimalism, abstract art, typography, '
            'nature, or illustration. Consider how the finished design will look when displayed.'
        ),
        'rules': [
            'Create one original wall art design in A3 size (297 x 420 mm), in portrait or '
            'landscape orientation.',
            'For raster artwork, use 300 dpi: approximately 3508 x 4961 pixels in portrait, or '
            'the reverse for landscape. A vector PDF should have an A3 page size.',
            'Submit the design as a high-resolution PNG, JPG, or PDF. You may use any design '
            'software.',
            'Include an explanation of up to 100 words describing the idea and inspiration '
            'behind your artwork.',
            'An interior mockup is optional. An editable source file is not required at the '
            'entry stage.',
            'Submit your own work and use only materials you have permission to use. If you use '
            'AI tools, disclose them and explain how they supported your work.',
            'Make sure any shared file or link can be opened by the organisers. The organisers '
            'will request permission before publishing, publicly sharing or commercially using '
            'submitted work.',
            'Entries will be assessed on relevance to the brief and audience, creativity and '
            'originality, skill, execution and clarity, and completion and technical '
            'requirements.',
        ],
    },
}


def brief_for(category: str) -> dict:
    """Return the brief for a category, with the shared fields filled in. {} when none."""
    brief = BRIEFS.get((category or '').strip())
    if not brief:
        return {}
    return {**COMMON, **brief}
