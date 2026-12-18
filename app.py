import logging
import sys

from flask import Flask, jsonify
from werkzeug.exceptions import RequestEntityTooLarge

import config
from routes.image_routes import image_bp, image_manager
from routes.pdf_routes import file_manager, pdf_bp


def create_app() -> Flask:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = config.MAX_CONTENT_LENGTH
    app.config["JSON_SORT_KEYS"] = False

    app.register_blueprint(pdf_bp)
    app.register_blueprint(image_bp)

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        return (
            jsonify(
                {
                    "success": False,
                    "error": (
                        f"File is too large. Maximum allowed size is "
                        f"{config.MAX_UPLOAD_SIZE_MB} MB."
                    ),
                }
            ),
            413,
        )

    @app.errorhandler(404)
    def handle_not_found(_err):
        return jsonify({"success": False, "error": "Requested resource not found."}), 404

    @app.errorhandler(500)
    def handle_server_error(err):
        app.logger.exception("Unhandled server error: %s", err)
        return (
            jsonify(
                {
                    "success": False,
                    "error": "An unexpected error occurred. Please try again.",
                }
            ),
            500,
        )

    file_manager.ensure_directories()
    file_manager.start_background_cleanup()
    image_manager.ensure_directories()
    image_manager.start_background_cleanup()

    return app


app = create_app()

if __name__ == "__main__":
    app.run(
        host=config.HOST,
        port=config.PORT,
        debug=False,
        threaded=True,
        use_reloader=False,
    )
