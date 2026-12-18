"""Notifications of the account lifecycle (SEC-V1-04, design section 11.2).

The package knows the messages that the lifecycle sends (invitations, password
resets and security notices), their Finnish texts and a provider neutral
interface for delivery. It does not know how a message is delivered: an SES or
other adapter is added later behind NotificationProvider.

No module of this package reads a request or builds a link from anything but
the validated CARELOG_PUBLIC_BASE_URL.
"""
