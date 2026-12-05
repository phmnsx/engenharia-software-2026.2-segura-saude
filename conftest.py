import sys
import os

# Adiciona a pasta src/matriz_service ao path, para que "import app" funcione
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "src", "matriz_service")))