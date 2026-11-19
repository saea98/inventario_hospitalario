from django.apps import AppConfig


class InventarioConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'inventario'

    def ready(self):
        # Señales de seguridad (login fallido → contador + LogSistema)
        from inventario import security_signals  # noqa: F401
