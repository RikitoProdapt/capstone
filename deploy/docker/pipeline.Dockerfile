# Flink のジョブ1つを application mode で動かすイメージ。JOB=intake か checks。
# 【未検証】このリポジトリを作った PC には Docker が無く、このファイルでビルドしたことがない。
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY pipeline/ ./
RUN mvn -q -DskipTests package

FROM flink:2.3.1-java17
ARG JOB
COPY --from=build /src/${JOB}/target/${JOB}-0.1.0-job.jar /opt/flink/usrlib/job.jar
