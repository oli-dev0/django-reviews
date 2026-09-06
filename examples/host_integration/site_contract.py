"""Interfaces the host project must provide or adapt for the Reviews app."""

# project.core.form_abuse:
#   create_verification_challenge, validate_verification
# project.core.client_ip:
#   get_trusted_client_ip(request, trusted_proxy_cidrs)
# project.routing:
#   is_local_preview_request(request), LOCAL_PUBLIC_NAMESPACE, reverse_public
# project.i18n:
#   LANGUAGE_CHOICES = (("en", "English"), ...)
# project.admin_site:
#   OwnerModelAdminMixin, admin_site, is_authorized_owner(actor)
# project.templatetags.site_tags:
#   site_url and language_url template tags
# project.templatetags.site_csp:
#   site_csp_nonce_attr template tag
#
# The host URL configuration must expose site_public:* and site_admin:* names
# used by reviews.constants, reviews.notifications, and the templates.
