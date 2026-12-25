FROM nginx:1.29-alpine
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY public /usr/share/nginx/html
# Страницу с заголовком нужного календаря собирает main
RUN rm /usr/share/nginx/html/index.html
