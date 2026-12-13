import csv
from datetime import date
from io import StringIO

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from freezegun import freeze_time

from feedback.models import Person, Semester, Veranstaltung


class ExportZensusTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('zensus-admin', password='pw')
        cls.semester = Semester.objects.create(semester=20265, fragebogen='2025', sichtbarkeit='ADM')
        cls.primary = Person.objects.create(
            vorname='Max', nachname='Müller', email='max@example.org', geschlecht='m',
        )
        cls.secondary = Person.objects.create(
            vorname='Anna', nachname='Groß', email='anna@example.org', geschlecht='w',
        )
        cls.lecture = Veranstaltung.objects.create(
            semester=cls.semester, typ='vu', name='Algorithmen; "Einführung"',
            lv_nr='20-00-4202-iv',
            grundstudium=True, evaluieren=True, anzahl=30,
            primaerdozent=cls.primary, verantwortlich=cls.secondary,
            auswertungstermin=date(2027, 2, 1), digitale_eval_type='L',
        )
        cls.lecture.ergebnis_empfaenger.add(cls.primary, cls.secondary)

    def setUp(self):
        self.enterContext(freeze_time('2027-02-02'))
        self.client.force_login(self.admin)
        self.url = reverse('feedback:export_zensus')

    def export(self, personen=False, **data):
        return self.client.get(self.url, {
            'semester': self.semester.semester,
            'csv_personen' if personen else 'csv_veranstaltungen': '',
            **data,
        })

    def rows(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')
        return list(csv.reader(StringIO(response.content.decode('utf-8-sig')), delimiter=';'))

    def test_page_and_dashboard_link(self):
        response = self.client.get(self.url)
        self.assertTemplateUsed(response, 'intern/export_zensus.html')
        self.assertContains(response, f'<form action="{self.url}" method="get">')
        self.assertContains(response, 'name="csv_personen"')
        self.assertContains(response, 'name="csv_veranstaltungen"')
        self.assertNotContains(response, 'name="start"')
        self.assertEqual(list(response.context['semester']), [self.semester])
        self.assertContains(self.client.get(reverse('feedback:intern-index')), 'href="%s"' % self.url)

    def test_downloads_work_back_to_back_with_csrf_checks_enabled(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.get(self.url).status_code, 200)
        for kind in ('personen', 'veranstaltungen'):
            with self.subTest(kind=kind):
                response = client.get(self.url, {'semester': self.semester.semester, f'csv_{kind}': ''})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Disposition'], f'attachment; filename="zensus_{kind}_WiSe_2026_27.csv"')
                self.assertIn('no-store', response['Cache-Control'])

        response = client.post(self.url, {'semester': self.semester.semester, 'csv_personen': ''})
        self.assertEqual(response.status_code, 403)

    def test_exports_require_superuser(self):
        for user in [None, User.objects.create_user('ordinary', password='pw')]:
            self.client.logout()
            if user:
                self.client.force_login(user)
            self.assertEqual(self.client.get(self.url).status_code, 302)
            for personen in [False, True]:
                self.assertEqual(self.export(personen).status_code, 302)

    def test_personen_matches_template(self):
        response = self.export(personen=True)
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="zensus_personen_WiSe_2026_27.csv"')
        rows = self.rows(response)
        self.assertEqual(rows[0], [
            'Anrede', 'Titel', 'Vorname', 'Name', 'E-Mail', 'FB', 'Externe ID',
            'Ergebnisse öffentlich', 'Lehrperson FB',
        ])
        self.assertEqual(rows[1:], [
            ['Herr', '', 'Max', 'Müller', 'max@example.org', 'FB20', 'max@example.org', 'ja', 'FB20'],
            ['Frau', '', 'Anna', 'Groß', 'anna@example.org', 'FB20', 'anna@example.org', 'ja', 'FB20'],
        ])

    def test_veranstaltungen_matches_template_and_splits_exercises(self):
        response = self.export()
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="zensus_veranstaltungen_WiSe_2026_27.csv"')
        rows = self.rows(response)
        self.assertEqual(rows[0], [
            'Nr', 'Vorname', 'Nachname', 'E-Mail', 'FB', 'Veranstaltungsname', 'Kategorie', 'Typ',
            'Start der Onlineevaluation', 'Ende der Onlineevaluation', 'Lehrende',
            'Studiengänge (TUD)', 'TAN oder Losung',
        ])
        expected = [
            '20-00-4202-v', 'Max', 'Müller', 'max@example.org', 'FB20',
            'Algorithmen; "Einführung"', 'WS2026/2027', 'FB20_V', '01.10.26', '01.02.27',
            '[max@example.org,anna@example.org]', 'FB20', 'Losung',
        ]
        self.assertEqual(rows[1], expected)
        expected[0] = '20-00-4202-u'
        expected[5] += ' (Übung)'
        expected[7] = 'FB20_Ü'
        self.assertEqual(rows[2], expected)
        self.assertEqual(len(rows), 3)

    def test_course_types_summer_and_tans(self):
        self.semester.semester = 20260
        self.semester.save()
        response = self.export(personen=True)
        self.assertEqual(response['Content-Disposition'], 'attachment; filename="zensus_personen_SoSe_2026.csv"')
        for typ, lv_nr, zensus_typ in [
            ('v', '20-00-4202-vl', 'FB20_V'),
            ('pr', '20-00-4202-pr', 'FB20_P'),
            ('se', '20-00-4202-se', 'FB20_S'),
        ]:
            with self.subTest(typ=typ):
                self.lecture.typ = typ
                self.lecture.lv_nr = lv_nr
                self.lecture.digitale_eval_type = 'T'
                self.lecture.save()
                response = self.export()
                self.assertEqual(response['Content-Disposition'], 'attachment; filename="zensus_veranstaltungen_SoSe_2026.csv"')
                rows = self.rows(response)
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[1][0], lv_nr)
                self.assertEqual(rows[1][6:8], ['SS2026', zensus_typ])
                self.assertEqual(rows[1][8], '01.04.26')
                self.assertEqual(rows[1][-1], 'TANs')

    def test_filters_and_deduplicates_people_by_email(self):
        other_semester = Semester.objects.create(semester=20260, fragebogen='2025', sichtbarkeit='ADM')
        for index, overrides in enumerate([
            {'semester': other_semester}, {'evaluieren': False}, {'anzahl': 0}, {'anzahl': None},
        ]):
            Veranstaltung.objects.create(**{
                'semester': self.semester, 'typ': 'v', 'name': 'Excluded %s' % index,
                'grundstudium': False, 'evaluieren': True, 'anzahl': 10,
                **overrides,
            })
        duplicate = Person.objects.create(vorname='Max', nachname='Müller', email=self.primary.email)
        self.lecture.ergebnis_empfaenger.add(duplicate)
        self.assertEqual(len(self.rows(self.export())), 3)
        self.assertEqual(len(self.rows(self.export(personen=True))), 3)

    def test_responsible_fallback_and_empty_optional_fields(self):
        self.lecture.primaerdozent = None
        self.lecture.auswertungstermin = None
        self.lecture.digitale_eval = False
        self.lecture.save()
        self.lecture.ergebnis_empfaenger.clear()
        row = self.rows(self.export())[1]
        self.assertEqual(row[1:4], ['Anna', 'Groß', 'anna@example.org'])
        self.assertEqual(row[9], '')
        self.assertEqual(row[10], '[anna@example.org]')
        self.assertEqual(row[-1], '')
        self.assertEqual(len(self.rows(self.export(personen=True))), 2)

    def test_responsible_fallback_is_first_in_teachers(self):
        self.lecture.primaerdozent = None
        self.lecture.save(update_fields=['primaerdozent'])
        for recipients in ([self.primary], [self.primary, self.secondary]):
            with self.subTest(recipients=recipients):
                self.lecture.ergebnis_empfaenger.set(recipients)
                for row in self.rows(self.export())[1:]:
                    self.assertEqual(row[3], 'anna@example.org')
                    self.assertEqual(row[10], '[anna@example.org,max@example.org]')

    def test_invalid_inputs(self):
        for data in [{'semester': ''}, {'semester': 'invalid'}, {'semester': 19990}]:
            with self.subTest(data=data):
                self.assertRedirects(self.export(**data), self.url)
        self.assertRedirects(self.client.post(self.url), self.url)
        self.assertEqual(self.client.put(self.url).status_code, 405)

    def test_course_end_before_semester_start_blocks_course_export(self):
        self.lecture.auswertungstermin = date(2026, 9, 30)
        self.lecture.save(update_fields=['auswertungstermin'])
        response = self.export()
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url), 'Der Start liegt nach dem Ende der Onlineevaluation')

    def test_missing_lv_nr_blocks_only_course_export(self):
        self.lecture.lv_nr = '   '
        self.lecture.save(update_fields=['lv_nr'])
        response = self.export()
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        page = self.client.get(self.url)
        self.assertContains(page, 'Fehlende LV-Nummer')
        self.assertContains(page, 'Algorithmen;')
        self.assertEqual(self.export(personen=True).status_code, 200)

    def test_missing_person_or_email_and_empty_semester(self):
        for email in ['', '   ']:
            self.primary.email = email
            self.primary.save(update_fields=['email'])
            for personen in [True, False]:
                with self.subTest(email=email, personen=personen):
                    response = self.export(personen)
                    self.assertRedirects(response, self.url, fetch_redirect_response=False)
                    self.assertContains(self.client.get(self.url), 'Fehlende E-Mail-Adresse')
        self.lecture.primaerdozent = None
        self.lecture.verantwortlich = None
        self.lecture.save()
        self.assertRedirects(self.export(), self.url)
        self.lecture.anzahl = 0
        self.lecture.save()
        self.assertRedirects(self.export(), self.url)

    def test_missing_teacher_surname_blocks_both_exports(self):
        for teacher, surname in [(self.primary, ''), (self.secondary, '   ')]:
            original = teacher.nachname
            teacher.nachname = surname
            teacher.save(update_fields=['nachname'])
            for personen in [True, False]:
                with self.subTest(teacher=teacher.email, personen=personen):
                    response = self.export(personen)
                    self.assertRedirects(response, self.url, fetch_redirect_response=False)
                    page = self.client.get(self.url)
                    self.assertContains(page, 'Fehlender Nachname')
                    self.assertContains(page, teacher.email)
            teacher.nachname = original
            teacher.save(update_fields=['nachname'])

    def test_incomplete_course_reports_a_validation_error(self):
        for field, value, message in [
            ('name', '   ', 'Fehlender Veranstaltungsname'),
            ('typ', '', 'Fehlender oder ungültiger Veranstaltungstyp'),
            ('digitale_eval_type', '', 'Bitte TANs oder Losung'),
        ]:
            with self.subTest(field=field):
                original = getattr(self.lecture, field)
                setattr(self.lecture, field, value)
                self.lecture.save(update_fields=[field])
                response = self.export()
                self.assertRedirects(response, self.url, fetch_redirect_response=False)
                self.assertContains(self.client.get(self.url), message)
                setattr(self.lecture, field, original)
                self.lecture.save(update_fields=[field])
