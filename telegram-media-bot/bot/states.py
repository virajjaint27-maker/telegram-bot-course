"""ConversationHandler state constants and user_data keys."""

(
    WAIT_EMAIL,
    WAIT_PASSWORD,
    WAIT_OTP,
    WAIT_DOWNLOAD_URL,
    WAIT_MEDIA_CHOICE,
    WAIT_BATCH_CHOICE,
) = range(6)

UD_LOGIN_CTX = "login_ctx"
UD_ADAPTER = "adapter_name"
UD_PENDING_ITEMS = "pending_items"
UD_PENDING_COURSES = "pending_courses"
UD_BATCH_RUNNING = "batch_running"
