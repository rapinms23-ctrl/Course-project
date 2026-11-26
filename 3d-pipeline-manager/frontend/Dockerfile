FROM node:20-alpine
WORKDIR /app
COPY package.json ./
RUN npm install
COPY . .
ENV API_URL=http://backend:8000
CMD ["npm", "run", "dev"]
