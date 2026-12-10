# Import the needed module directly.
"""The industry engine: wording, product features and defaults per industry.

The engine is read only. It has no write API: it never stores, applies or
changes a setting, a visit or any other data. Defaults are used only when a
new setting or a new visit is created and never overwrite existing user
settings or historical visits. An industry is not a security control and
never grants a role, a permission or a customer profile.
"""
