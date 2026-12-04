def COMPONENTS = [
    ['api', 'backend/Dockerfile'],
    ['etl', 'data_pipeline/Dockerfile'],
    ['dashboard', 'frontend/Dockerfile'],
]

def inPython(String command) {
    sh """docker run --rm -u \$(id -u):\$(id -g) -e HOME=/tmp -e PIP_CACHE_DIR=/ws/.pip-cache \
        -v "\$WORKSPACE":/ws -w /ws ${env.PYTHON_IMAGE} sh -c '${command}'"""
}

pipeline {
    agent any

    triggers {
        pollSCM('H/2 * * * *')
    }

    options {
        timestamps()
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '15'))
        timeout(time: 45, unit: 'MINUTES')
    }

    environment {
        DOCKERHUB_USER = 'djeb94'
        PYTHON_IMAGE = 'python:3.11-slim'
        SCANNER_IMAGE = 'sonarsource/sonar-scanner-cli:11'
        K8S_NAMESPACE = 'urban-mobility'
        API_URL = "http://${env.K8S_HOST}:30080"
        DASHBOARD_URL = "http://${env.K8S_HOST}:30501"
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.IMAGE_TAG = sh(returnStdout: true, script: 'git rev-parse --short=7 HEAD').trim()
                }
                echo "Version construite : ${env.IMAGE_TAG}"
            }
        }

        stage('Préparation') {
            steps {
                inPython('python -m venv --clear .venv-ci && .venv-ci/bin/pip install -q -r requirements.txt')
            }
        }

        stage('Tests') {
            steps {
                inPython('.venv-ci/bin/pytest -q -p no:cacheprovider --junitxml=reports/junit.xml')
            }
            post {
                always {
                    junit allowEmptyResults: false, testResults: 'reports/junit.xml'
                    archiveArtifacts artifacts: 'coverage.xml', fingerprint: true
                }
            }
        }

        stage('Analyse SonarQube + Quality Gate') {
            steps {
                withSonarQubeEnv('sonarqube') {
                    sh '''docker run --rm --network host -u $(id -u):$(id -g) \
                        -e HOME=/tmp -e SONAR_USER_HOME=/tmp/.sonar \
                        -e SONAR_HOST_URL="$SONAR_HOST_URL" -e SONAR_TOKEN="$SONAR_AUTH_TOKEN" \
                        -v "$WORKSPACE":/ws -w /ws "$SCANNER_IMAGE" \
                        -Dsonar.projectBaseDir=/ws -Dsonar.working.directory=/ws/.scannerwork \
                        -Dsonar.projectVersion="$IMAGE_TAG"'''
                }
            }
        }

        stage('Build Docker') {
            steps {
                script {
                    for (component in COMPONENTS) {
                        def image = "${env.DOCKERHUB_USER}/urban-mobility-${component[0]}"
                        sh "docker build -f ${component[1]} -t ${image}:${env.IMAGE_TAG} -t ${image}:latest ."
                    }
                }
            }
        }

        stage('Publication Docker Hub') {
            steps {
                withCredentials([usernamePassword(credentialsId: 'dockerhub', usernameVariable: 'DH_USER', passwordVariable: 'DH_TOKEN')]) {
                    sh 'echo "$DH_TOKEN" | docker login -u "$DH_USER" --password-stdin'
                }
                script {
                    for (component in COMPONENTS) {
                        def image = "${env.DOCKERHUB_USER}/urban-mobility-${component[0]}"
                        sh "docker push ${image}:${env.IMAGE_TAG} && docker push ${image}:latest"
                    }
                }
            }
        }

        stage('Déploiement Kubernetes') {
            steps {
                withCredentials([file(credentialsId: 'kubeconfig', variable: 'KUBECONFIG')]) {
                    sh '''
                        kubectl -n "$K8S_NAMESPACE" set image deployment/api api="$DOCKERHUB_USER/urban-mobility-api:$IMAGE_TAG"
                        kubectl -n "$K8S_NAMESPACE" set image deployment/dashboard dashboard="$DOCKERHUB_USER/urban-mobility-dashboard:$IMAGE_TAG"
                        kubectl -n "$K8S_NAMESPACE" set image cronjob/etl etl="$DOCKERHUB_USER/urban-mobility-etl:$IMAGE_TAG"
                        kubectl -n "$K8S_NAMESPACE" rollout status deployment/api --timeout=180s
                        kubectl -n "$K8S_NAMESPACE" rollout status deployment/dashboard --timeout=180s
                    '''
                }
            }
            post {
                failure {
                    withCredentials([file(credentialsId: 'kubeconfig', variable: 'KUBECONFIG')]) {
                        sh '''
                            kubectl -n "$K8S_NAMESPACE" rollout undo deployment/api || true
                            kubectl -n "$K8S_NAMESPACE" rollout undo deployment/dashboard || true
                        '''
                    }
                }
            }
        }

        stage('Vérification') {
            steps {
                withCredentials([file(credentialsId: 'kubeconfig', variable: 'KUBECONFIG')]) {
                    sh '''
                        kubectl -n "$K8S_NAMESPACE" get pods,svc,pvc,endpoints -o wide
                        kubectl -n "$K8S_NAMESPACE" get deployment api -o jsonpath='{.spec.template.spec.containers[0].image}' | grep -q ":$IMAGE_TAG$"
                        curl -fsS --retry 10 --retry-delay 5 --retry-all-errors "$API_URL/api/health"
                        curl -fsS --retry 10 --retry-delay 5 --retry-all-errors "$DASHBOARD_URL/_stcore/health"
                    '''
                }
            }
        }
    }

    post {
        always {
            sh 'docker logout || true'
            sh 'docker image prune -f || true'
        }
        success {
            echo "Version ${env.IMAGE_TAG} testée, analysée, publiée et déployée."
        }
    }
}
