from dataclasses import dataclass

from pntos.cobra.config import BaseConfig


@dataclass
class ExperimentalCobraUiConfig(BaseConfig):
    """Configuration for CobraUiPlugin."""

    group: str  # Inherited field
    cors_allowed_origins: tuple[str, ...] = (
        'http://localhost:5001',
        'http://127.0.0.1:5001',
    )
    """
    CORS allowed origins for WebSocket connections.
    Examples: ['http://localhost:3000', 'https://example.com']
    """
    host: str = 'localhost'
    """Host address to bind the web server to."""
    port: int = 5001
    """Port to run the web server on."""
    send_throttle: int = 30
    """Maximum number of registry updates to send to the front-end every second."""
    static_folder: str | None = None
    """
    Path to static folder to serve. Any uploaded files will be saved in
    ``{static_folder}/uploads/``. Additionally, any files in this directory will be
    available to the web interface - do not put sensitive data here. This field is
    optional because the UI plugin has a default path it checks for the assets.
    Providing this path will overload the default path.
    """
