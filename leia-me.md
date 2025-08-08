# Muito importante:
O gitlab-runner precisa rodar como serviço, e nunca como usuario do sistema


# Remove todo o build docker
docker-compose down --volumes --rmi all --remove-orphans
docker system prune -a --volumes

# rodar main.py
python -m uvicorn main:app --host 0.0.0.0 --port 6000 --reload

# senha certa : 
t1c0ml8r@

