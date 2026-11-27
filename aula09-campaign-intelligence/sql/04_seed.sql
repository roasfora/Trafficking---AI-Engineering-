-- Aula 09 - dimensoes estaticas. O target de negocio vem de config/targets.yaml (sincronizado para
-- ml.business_targets por data.generate_dataset): NAO esta hardcoded no dashboard.
INSERT INTO analytics.providers (provider, display_name, short_code) VALUES
    ('erobella',     'Erobella',     'ER'),
    ('trafficjunky', 'TrafficJunky', 'TJ'),
    ('voluum',       'Voluum',       'VO')
ON CONFLICT DO NOTHING;
